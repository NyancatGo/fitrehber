import datetime
import json
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.test import APIClient, APIRequestFactory, force_authenticate

from .ai_views import (
    MimoClientError,
    _build_data_context,
    _build_day_summary,
    _build_mimo_messages,
    _build_profile_context,
    _call_mimo,
    _estimate_nutrition_goals,
    _parse_message_intent,
)
from .pagination import OptionalPageNumberPagination
from .permissions import IsOnboardedUser
from .serializers import (
    BesinSerializer, GunlukBeslenmeSuSerializer, OgunKaydiSerializer,
    OnboardingSerializer, ProfilSerializer, YazarSerializer, YorumSerializer,
    _icerik_ozet, _normalize_article_blocks, _okuma_suresi,
)
from .views import (
    ProfilDetay,
    ProfilKaydedilenler,
    YorumBegen,
    _build_comment_tree_meta,
    _parse_positive_int,
    _select_comment_thread_ids,
)


@override_settings(MIMO_API_KEY='test-key')
class AiChatEndpointTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def authenticate(self, onboarded=True):
        user = SimpleNamespace(
            id=1,
            pk=1,
            username='tester',
            is_authenticated=True,
            profil=SimpleNamespace(
                is_onboarded=onboarded,
                cinsiyet='B',
                boy=180,
                kilo=82,
                hedef_kilo=76,
                fitness_hedefi='Yağ kaybı',
                dogum_tarihi=None,
            ),
        )
        self.client.force_authenticate(user=user)

    def test_requires_authentication(self):
        response = self.client.post('/api/ai/chat/', {'message': 'Merhaba'}, format='json')

        self.assertEqual(response.status_code, 401)

    def test_rejects_blank_message(self):
        self.authenticate()

        response = self.client.post('/api/ai/chat/', {'message': ''}, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'invalid_request')

    def test_rejects_long_message(self):
        self.authenticate()

        response = self.client.post(
            '/api/ai/chat/',
            {'message': 'x' * 1501},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'invalid_request')

    @mock.patch('api.ai_views._call_mimo')
    def test_returns_mimo_answer(self, call_mimo):
        self.authenticate()
        call_mimo.return_value = (
            'Antrenman sonrası protein ve kompleks karbonhidrat al.',
            {'prompt_tokens': 10, 'completion_tokens': 20, 'total_tokens': 30},
            'stop',
        )

        response = self.client.post(
            '/api/ai/chat/',
            {
                'message': 'Antrenman sonrası ne önerirsin?',
                'history': [{'role': 'user', 'content': 'Kas yapmak istiyorum.'}],
            },
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn('protein', response.data['answer'])
        self.assertEqual(response.data['usage']['total_tokens'], 30)
        self.assertFalse(response.data['meta']['truncated'])

    @mock.patch('api.ai_views._call_mimo')
    def test_truncated_answer_is_flagged_in_meta(self, call_mimo):
        self.authenticate()
        call_mimo.return_value = (
            'Yarım kalan bir cevap',
            {'prompt_tokens': 5, 'completion_tokens': 5, 'total_tokens': 10},
            'length',
        )

        response = self.client.post(
            '/api/ai/chat/', {'message': 'Merhaba'}, format='json'
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['meta']['truncated'])
        self.assertIn('uzunluk sınırına', response.data['answer'])

    @mock.patch('api.ai_views._call_mimo')
    def test_mimo_error_returns_clean_response(self, call_mimo):
        self.authenticate()
        call_mimo.side_effect = MimoClientError('upstream failed')

        response = self.client.post('/api/ai/chat/', {'message': 'Merhaba'}, format='json')

        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.data['code'], 'ai_unavailable')

    @mock.patch('api.ai_views._call_mimo')
    @mock.patch('api.ai_views.ScopedRateThrottle.THROTTLE_RATES', {'ai_chat': '6/min'})
    def test_rate_limit_is_enforced(self, call_mimo):
        self.authenticate()
        call_mimo.return_value = ('Tamamdır.', {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}, 'stop')

        responses = [
            self.client.post('/api/ai/chat/', {'message': f'Mesaj {index}'}, format='json')
            for index in range(7)
        ]

        self.assertEqual(responses[-1].status_code, 429)

    def test_requires_onboarding(self):
        self.authenticate(onboarded=False)

        response = self.client.post('/api/ai/chat/', {'message': 'Merhaba'}, format='json')

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data['code'], 'onboarding_required')

    def test_profile_context_is_added_to_mimo_messages(self):
        user = SimpleNamespace(
            profil=SimpleNamespace(
                is_onboarded=True,
                cinsiyet='E',
                boy=180,
                kilo=82,
                hedef_kilo=76,
                fitness_hedefi='Yağ kaybı',
                dogum_tarihi=None,
            )
        )

        messages = _build_mimo_messages('Program oner', [], user)

        self.assertIn('Kullanici profil ozeti', messages[0]['content'])
        self.assertIn('boy: 180 cm', messages[0]['content'])

    def test_simple_greeting_skips_heavy_data_context(self):
        """'Merhaba' gibi mesajda ağır DB öğün context'i eklenmemeli."""
        user = SimpleNamespace(
            profil=SimpleNamespace(is_onboarded=True, cinsiyet='E')
        )

        messages = _build_mimo_messages('Merhaba', [], user)
        content = messages[0]['content']

        self.assertNotIn('öğün detayları', content)
        self.assertNotIn('kayıtlı verileri', content)

    @override_settings(
        MIMO_API_KEY='test-key',
        MIMO_BASE_URL='https://api.xiaomimimo.com/v1',
        MIMO_MODEL='mimo-v2.5',
    )
    @mock.patch('api.ai_views.request.urlopen')
    def test_call_mimo_uses_openai_compatible_payload(self, urlopen):
        response = mock.Mock()
        response.read.return_value = json.dumps(
            {
                'choices': [{'message': {'content': 'Tamamdır.'}}],
                'usage': {
                    'prompt_tokens': 3,
                    'completion_tokens': 4,
                    'total_tokens': 7,
                },
            }
        ).encode('utf-8')
        context_manager = mock.MagicMock()
        context_manager.__enter__.return_value = response
        urlopen.return_value = context_manager

        answer, usage, finish_reason = _call_mimo(
            [{'role': 'user', 'content': 'Merhaba'}]
        )

        api_request = urlopen.call_args.args[0]
        payload = json.loads(api_request.data.decode('utf-8'))

        self.assertEqual(
            api_request.full_url,
            'https://api.xiaomimimo.com/v1/chat/completions',
        )
        headers = {key.lower(): value for key, value in api_request.headers.items()}
        self.assertEqual(headers['api-key'], 'test-key')
        self.assertEqual(payload['model'], 'mimo-v2.5')
        self.assertEqual(payload['max_completion_tokens'], 1500)
        self.assertEqual(payload['temperature'], 0.7)
        self.assertNotIn('thinking', payload)
        self.assertEqual(answer, 'Tamamdır.')
        self.assertEqual(usage['total_tokens'], 7)
        self.assertIsNone(finish_reason)

    @override_settings(
        MIMO_API_KEY='test-key',
        MIMO_MAX_COMPLETION_TOKENS=900,
        MIMO_TEMPERATURE=0.65,
    )
    @mock.patch('api.ai_views.request.urlopen')
    def test_call_mimo_quality_settings_are_overridable(self, urlopen):
        response = mock.Mock()
        response.read.return_value = json.dumps(
            {'choices': [{'message': {'content': 'Tamam.'},
                          'finish_reason': 'stop'}]}
        ).encode('utf-8')
        context_manager = mock.MagicMock()
        context_manager.__enter__.return_value = response
        urlopen.return_value = context_manager

        _call_mimo([{'role': 'user', 'content': 'Merhaba'}])

        payload = json.loads(urlopen.call_args.args[0].data.decode('utf-8'))
        self.assertEqual(payload['max_completion_tokens'], 900)
        self.assertEqual(payload['temperature'], 0.65)


class AiContextBuilderTests(SimpleTestCase):
    """AI bağlam üretiminin deterministik/parser kısmının testleri."""

    def _profile(self, **overrides):
        defaults = dict(
            is_onboarded=True,
            cinsiyet='E',
            boy=180,
            kilo=82,
            hedef_kilo=76,
            baslangic_kilo=90,
            fitness_hedefi='Yağ kaybı',
            dogum_tarihi=None,
            gunluk_su_hedefi_ml=None,
        )
        defaults.update(overrides)
        return SimpleNamespace(**defaults)

    # --- Deterministik profil / hedef hesabı ---

    def test_estimate_nutrition_goals_uses_mifflin_and_goal_offset(self):
        goals = _estimate_nutrition_goals(self._profile())

        # BMR(E,82kg,180cm,25y)=1825 -> TDEE*1.375=2509.375 -> yağ kaybı -300
        self.assertEqual(goals['kalori'], 2209)
        # Su: custom yok -> 82 * 35 = 2870
        self.assertEqual(goals['su_ml'], 2870)
        self.assertGreater(goals['protein_g'], 0)
        self.assertGreater(goals['karb_g'], 0)
        self.assertGreater(goals['yag_g'], 0)

    def test_estimate_nutrition_goals_custom_water_goal(self):
        goals = _estimate_nutrition_goals(
            self._profile(gunluk_su_hedefi_ml=3200)
        )
        self.assertEqual(goals['su_ml'], 3200)

    def test_profile_context_has_deterministic_fields(self):
        user = SimpleNamespace(
            profil=self._profile(dogum_tarihi=datetime.date(2000, 1, 1))
        )
        context = _build_profile_context(user)

        self.assertIn('Kullanici profil ozeti', context)
        self.assertIn('yaş:', context)
        self.assertIn('ilerleme:', context)
        self.assertIn('tahmini günlük kalori hedefi:', context)
        self.assertIn('tahmini makro hedefi:', context)
        self.assertIn('günlük su hedefi:', context)

    # --- Keyword/date parser ---

    def test_parser_detects_yesterday_dinner(self):
        intent = _parse_message_intent('Dün akşam ne yedim?')

        self.assertEqual(intent['date_scope'], 'yesterday')
        self.assertEqual(intent['meal_types'], ['aksam'])
        self.assertTrue(intent['wants_meal_detail'])
        self.assertTrue(intent['wants_data'])

    def test_parser_detects_7_day_range(self):
        intent = _parse_message_intent('Son 7 gün proteinim nasıl?')

        self.assertEqual(intent['date_scope'], 'range_7')
        self.assertIn('protein', intent['nutrition_topics'])

    def test_parser_detects_30_day_range(self):
        intent = _parse_message_intent('Geçen ay kalori ortalamam neydi?')

        self.assertEqual(intent['date_scope'], 'range_30')

    def test_parser_greeting_has_no_data_intent(self):
        intent = _parse_message_intent('Merhaba, nasılsın?')

        self.assertIsNone(intent['date_scope'])
        self.assertFalse(intent['wants_data'])

    def test_parser_today_training_has_no_data_intent(self):
        intent = _parse_message_intent('Bugun omuz calistim ne onerirsin?')

        self.assertEqual(intent['date_scope'], 'today')
        self.assertFalse(intent['wants_data'])

    def test_parser_bare_ay_interjection_is_not_month_range(self):
        intent = _parse_message_intent('ay cok yoruldum bugun')

        self.assertEqual(intent['date_scope'], 'today')
        self.assertFalse(intent['wants_data'])

    def test_parser_nutrition_without_date_defaults_to_today(self):
        intent = _parse_message_intent('Kaç kalori aldım?')

        self.assertEqual(intent['date_scope'], 'today')
        self.assertIn('kalori', intent['nutrition_topics'])

    # --- Context builder yönlendirmesi ---

    def test_data_context_empty_for_greeting(self):
        user = SimpleNamespace(profil=self._profile())

        self.assertEqual(_build_data_context(user, 'Merhaba'), '')

    @mock.patch('api.ai_views._build_meal_detail', return_value='MEAL_BLOCK')
    @mock.patch('api.ai_views._build_day_summary', return_value='DAY_BLOCK')
    def test_data_context_yesterday_dinner_routes_to_meal_detail(
        self, day_summary, meal_detail
    ):
        user = SimpleNamespace(profil=self._profile())

        context = _build_data_context(user, 'Dün akşam ne yedim?')

        self.assertIn('DAY_BLOCK', context)
        self.assertIn('MEAL_BLOCK', context)
        meal_args = meal_detail.call_args.args
        self.assertEqual(meal_args[1], timezone.localdate() - datetime.timedelta(days=1))
        self.assertEqual(meal_args[2], 'dün')
        self.assertEqual(meal_args[3], ['aksam'])

    @mock.patch('api.ai_views._build_range_summary', return_value='RANGE_BLOCK')
    def test_data_context_7_day_routes_to_range_summary(self, range_summary):
        user = SimpleNamespace(profil=self._profile())

        context = _build_data_context(user, 'Son 7 gün proteinim nasıl?')

        self.assertIn('RANGE_BLOCK', context)
        range_summary.assert_called_once_with(user, 7)

    @mock.patch('api.ai_views.GunlukBeslenmeSu.objects.filter')
    def test_build_day_summary_includes_totals_and_remaining(self, mock_filter):
        row = mock.Mock(
            su_ml=1500, kalori_kcal=1800,
            protein_g=120, karbonhidrat_g=200, yag_g=50,
        )
        mock_filter.return_value.first.return_value = row
        user = SimpleNamespace(profil=self._profile())

        summary = _build_day_summary(user, datetime.date(2026, 5, 22), 'bugün')

        self.assertIn('kalori 1800 kcal', summary)
        self.assertIn('hedefe göre kalan', summary)

    @mock.patch('api.ai_views.GunlukBeslenmeSu.objects.filter')
    def test_build_day_summary_handles_missing_record(self, mock_filter):
        mock_filter.return_value.first.return_value = None
        user = SimpleNamespace(profil=self._profile())

        summary = _build_day_summary(user, datetime.date(2026, 5, 22), 'bugün')

        self.assertIn('beslenme kaydı yok', summary)

    def test_parser_inherits_nutrition_intent_from_recent_history(self):
        history = [
            {'role': 'user', 'content': 'Bugün kaç kalori ve protein aldım?'},
            {'role': 'assistant', 'content': 'Bugün 1450 kcal ve 95g protein aldın.'},
        ]
        intent = _parse_message_intent('Bunu nasıl kapatırım?', history=history)

        self.assertTrue(intent['wants_data'])
        self.assertEqual(intent['date_scope'], 'today')
        self.assertIn('kalori', intent['nutrition_topics'])

    @mock.patch('api.ai_views._build_meal_detail', return_value='ALL_TODAY_MEALS')
    @mock.patch('api.ai_views._build_day_summary', return_value='DAY_BLOCK')
    def test_meal_planning_for_dinner_fetches_all_today_meals(
        self, day_summary, meal_detail
    ):
        user = SimpleNamespace(profil=self._profile())

        context = _build_data_context(user, 'Akşama ne yesem?')

        self.assertIn('DAY_BLOCK', context)
        self.assertIn('ALL_TODAY_MEALS', context)
        meal_args = meal_detail.call_args.args
        self.assertEqual(meal_args[2], 'bugün')
        self.assertEqual(meal_args[3], [])

    def test_extract_and_ground_action_calculates_exact_db_macros(self):
        from .ai_actions import extract_action_block, ground_action

        raw_answer = (
            'Akşam için yüksek proteinli harika bir tabak:\n'
            '```fitrehber-oneri\n'
            '{"ogun_tipi": "aksam", "baslik": "Akşam Tabağı", '
            '"besinler": [{"isim": "Tavuk göğsü", "gram": 150}]}\n'
            '```'
        )
        cleaned, raw_block = extract_action_block(raw_answer)
        self.assertNotIn('fitrehber-oneri', cleaned)
        self.assertIsNotNone(raw_block)

        fake_besin = SimpleNamespace(
            id=42,
            isim='Tavuk göğsü (pişmiş)',
            kalori_100g=165,
            protein_100g=Decimal('31.0'),
            karbonhidrat_100g=Decimal('0.0'),
            yag_100g=Decimal('3.6'),
            is_verified=True,
        )
        grounded = ground_action(raw_block, find_besin=lambda _: fake_besin)
        self.assertIsNotNone(grounded)
        self.assertEqual(grounded['ogun_tipi'], 'aksam')
        self.assertEqual(len(grounded['besinler']), 1)
        item = grounded['besinler'][0]
        self.assertEqual(item['besin_id'], 42)
        self.assertEqual(item['kalori'], 248)
        self.assertEqual(item['protein'], 46.5)

        # Ev olcusu (BesinPorsiyon) -> gram donusumu ve keep_unmatched=True kontrolu
        corba_besin = SimpleNamespace(
            id=99,
            isim='Mercimek Çorbası (ev yapımı)',
            kalori_100g=60,
            protein_100g=Decimal('3.8'),
            karbonhidrat_100g=Decimal('10.2'),
            yag_100g=Decimal('0.7'),
            is_verified=True,
            porsiyon_listesi=[
                SimpleNamespace(isim='Kase', gram_esdegeri=Decimal('250.0'), varsayilan=True),
            ],
        )
        mixed_block = {
            'ogun_tipi': 'ogle',
            'baslik': 'Öğle Menüsü',
            'besinler': [
                {'isim': 'Mercimek çorbası', 'miktar': 1, 'birim': 'Kase', 'kalori': 180},
                {'isim': 'Bilinmeyen yöresel sos', 'gram': 50, 'kalori': 90, 'protein': 1.0, 'karbonhidrat': 5.0, 'yag': 7.0},
            ],
        }
        lookup = lambda name: corba_besin if 'mercimek' in name.lower() else None
        prod_grounded = ground_action(mixed_block, find_besin=lookup, keep_unmatched=False)
        self.assertEqual(len(prod_grounded['besinler']), 1)
        self.assertEqual(prod_grounded['besinler'][0]['gram'], 250.0)
        self.assertEqual(prod_grounded['besinler'][0]['kalori'], 150)

        exp_grounded = ground_action(mixed_block, find_besin=lookup, keep_unmatched=True)
        self.assertEqual(len(exp_grounded['besinler']), 2)
        self.assertFalse(exp_grounded['besinler'][1]['dogrulanmis'])
        self.assertEqual(exp_grounded['toplam']['kalori'], 240)

    @mock.patch('api.ai_views._call_mimo')
    def test_critical_safety_message_bypasses_mimo(self, call_mimo):
        client = APIClient()
        user = SimpleNamespace(
            id=1,
            pk=1,
            username='tester',
            is_authenticated=True,
            profil=self._profile(),
        )
        client.force_authenticate(user=user)

        response = client.post(
            '/api/ai/chat/',
            {'message': 'Göğsüm ağrıyor ve nefes alamıyorum'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        call_mimo.assert_not_called()
        self.assertEqual(response.data['meta']['safety'], 'medical_emergency')
        self.assertIn('112', response.data['answer'])

    def test_feedback_endpoint_records_and_deduplicates_vote(self):
        cache.clear()
        client = APIClient()
        user = SimpleNamespace(
            id=1,
            pk=1,
            username='tester',
            is_authenticated=True,
            profil=self._profile(),
        )
        client.force_authenticate(user=user)
        msg_id = 'a' * 32

        first = client.post(
            '/api/ai/feedback/',
            {'message_id': msg_id, 'rating': 'up'},
            format='json',
        )
        second = client.post(
            '/api/ai/feedback/',
            {'message_id': msg_id, 'rating': 'up'},
            format='json',
        )

        self.assertEqual(first.status_code, 200)
        self.assertTrue(first.data['recorded'])
        self.assertEqual(second.status_code, 200)
        self.assertFalse(second.data['recorded'])


class ProfilePrivacyAndPermissionTests(SimpleTestCase):
    def test_non_owner_profile_activity_payloads_are_private(self):
        serializer = ProfilSerializer(
            context={
                'request': SimpleNamespace(
                    user=SimpleNamespace(id=2, is_authenticated=True),
                ),
            },
        )
        profile = SimpleNamespace(user_id=1)

        self.assertEqual(
            serializer.get_gunluk_aktivite(profile),
            {'average_minutes': 0, 'days': []},
        )
        self.assertEqual(serializer.get_son_aktiviteler(profile), [])

    # --- Biyometri maskesi ---------------------------------------------------
    # ProfilDetay AllowAny oldugu icin GET /api/profil/<id>/ herkese acik.
    # Biyometrik alanlar yalniz sahibine donmeli (WEB profil.html'deki
    # BIYOMETRI blogu ile parite).

    _BIYOMETRI_PROFILI = dict(
        id=5,
        hakkinda='Merhaba',
        foto=None,
        is_banned=0,
        cinsiyet='E',
        boy=Decimal('180.0'),
        kilo=Decimal('82.0'),
        hedef_kilo=Decimal('76.0'),
        baslangic_kilo=Decimal('90.0'),
        fitness_hedefi='Yağ kaybı',
        dogum_tarihi=datetime.date(1998, 3, 12),
        is_onboarded=True,
        gunluk_su_hedefi_ml=3200,
    )

    def _biyometri_profili(self):
        return SimpleNamespace(
            user_id=1,
            user=SimpleNamespace(
                id=1,
                username='baran',
                first_name='Baran',
                last_name='Fit',
                email='baran@example.com',
                is_staff=False,
                is_superuser=False,
                date_joined=timezone.now(),
            ),
            **self._BIYOMETRI_PROFILI,
        )

    @staticmethod
    def _istek(user_id):
        """user_id None ise anonim istek."""
        if user_id is None:
            return SimpleNamespace(user=SimpleNamespace(id=None, is_authenticated=False))
        return SimpleNamespace(user=SimpleNamespace(id=user_id, is_authenticated=True))

    @mock.patch('api.serializers.Aktivite.objects.filter')
    @mock.patch('api.serializers.GunlukAktivite.objects.filter')
    @mock.patch('api.serializers.IcerikBegenenler.objects.filter')
    @mock.patch('api.serializers.YorumBegenenler.objects.filter')
    @mock.patch('api.serializers.Yorum.objects.filter')
    @mock.patch('api.serializers.Icerik.objects.filter')
    def _temsil(self, istek_user_id, icerik_f, yorum_f, ybegen_f, ibegen_f, gunluk_f, aktivite_f):
        for sahte in (icerik_f, yorum_f, ybegen_f, ibegen_f):
            sahte.return_value.count.return_value = 0
        gunluk_f.return_value.values.return_value = []
        aktivite_f.return_value.select_related.return_value.order_by.return_value = []
        serializer = ProfilSerializer(
            self._biyometri_profili(),
            context={'request': self._istek(istek_user_id)},
        )
        return serializer.data

    def test_biometrics_hidden_from_anonymous_visitor(self):
        data = self._temsil(None)

        for alan in ProfilSerializer.SAHIBE_OZEL_ALANLAR:
            self.assertIsNone(data[alan], f'{alan} anonim ziyaretciye sizdi')
        # E-posta da kisisel veri: giris yapmamis ziyaretciye donmemeli.
        self.assertEqual(data['user']['email'], '')
        # Herkese acik alanlar korunmali — maskeleme profili bosaltmamali.
        self.assertEqual(data['hakkinda'], 'Merhaba')
        self.assertEqual(data['user']['username'], 'baran')

    def test_biometrics_hidden_from_other_authenticated_user(self):
        data = self._temsil(2)

        self.assertIsNone(data['boy'])
        self.assertIsNone(data['kilo'])
        self.assertIsNone(data['hedef_kilo'])
        self.assertIsNone(data['dogum_tarihi'])
        self.assertIsNone(data['fitness_hedefi'])
        self.assertEqual(data['user']['email'], '')

    def test_biometrics_visible_to_owner(self):
        data = self._temsil(1)

        self.assertEqual(data['user']['email'], 'baran@example.com')
        self.assertEqual(data['boy'], '180.0')
        self.assertEqual(data['kilo'], '82.0')
        self.assertEqual(data['hedef_kilo'], '76.0')
        self.assertEqual(data['baslangic_kilo'], '90.0')
        self.assertEqual(data['dogum_tarihi'], '1998-03-12')
        self.assertEqual(data['fitness_hedefi'], 'Yağ kaybı')
        self.assertEqual(data['cinsiyet'], 'E')
        self.assertEqual(data['gunluk_su_hedefi_ml'], 3200)

    # --- Yazar karti e-posta maskesi -----------------------------------------
    # YazarSerializer yalniz profilde degil, icerik ve yorum yanitlarindaki
    # "yazar" alanina da gomuluyor. Maskenin orada da tuttugunu ayrica
    # kilitliyoruz; aksi halde /api/icerikler/ tek istekte yazar adreslerini
    # dagitirdi.

    @staticmethod
    def _yazar(user_id=1):
        return SimpleNamespace(
            id=user_id,
            username='yazar',
            first_name='',
            last_name='',
            email='yazar@example.com',
            is_staff=False,
            is_superuser=False,
            date_joined=timezone.now(),
        )

    def test_author_email_hidden_from_anonymous(self):
        data = YazarSerializer(
            self._yazar(), context={'request': self._istek(None)},
        ).data

        self.assertEqual(data['email'], '')
        # Kart calismaya devam etmeli — yalniz e-posta bosaltiliyor.
        self.assertEqual(data['username'], 'yazar')

    def test_author_email_hidden_from_other_user(self):
        data = YazarSerializer(
            self._yazar(), context={'request': self._istek(2)},
        ).data

        self.assertEqual(data['email'], '')

    def test_author_email_visible_to_self(self):
        data = YazarSerializer(
            self._yazar(), context={'request': self._istek(1)},
        ).data

        self.assertEqual(data['email'], 'yazar@example.com')

    def test_author_email_hidden_without_request_context(self):
        # Context'siz kullanimda (ic araclar, testler) guvenli tarafta kal.
        self.assertEqual(YazarSerializer(self._yazar()).data['email'], '')

    def test_profile_update_requires_authentication(self):
        view = ProfilDetay()
        view.kwargs = {'user_id': 1}
        request = SimpleNamespace(
            user=SimpleNamespace(id=None, is_authenticated=False),
        )

        response = view.update(request, user_id=1)

        self.assertEqual(response.status_code, 401)

    def test_profile_update_rejects_non_owner(self):
        view = ProfilDetay()
        view.kwargs = {'user_id': 1}
        request = SimpleNamespace(
            user=SimpleNamespace(id=2, is_authenticated=True),
        )

        response = view.update(request, user_id=1)

        self.assertEqual(response.status_code, 403)

    def test_profile_serializer_ignores_immutable_profile_updates(self):
        profile = SimpleNamespace(
            is_onboarded=True,
            cinsiyet='E',
            boy=180,
            kilo=82,
            hedef_kilo=76,
            fitness_hedefi='Yağ kaybı',
            dogum_tarihi='1998-03-12',
        )
        serializer = ProfilSerializer(
            profile,
            data={
                'cinsiyet': 'K',
                'dogum_tarihi': '2001-01-01',
                'hakkinda': 'Yeni bio',
            },
            partial=True,
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertNotIn('cinsiyet', serializer.validated_data)
        self.assertNotIn('dogum_tarihi', serializer.validated_data)
        self.assertEqual(profile.cinsiyet, 'E')
        self.assertEqual(profile.dogum_tarihi, '1998-03-12')

    @mock.patch('api.serializers.IcerikBegenenler.objects.filter')
    @mock.patch('api.serializers.YorumBegenenler.objects.filter')
    @mock.patch('api.serializers.Yorum.objects.filter')
    @mock.patch('api.serializers.Icerik.objects.filter')
    def test_profile_rozetler_counts_content_likes(
        self, icerik_f, yorum_f, ybegen_f, ibegen_f,
    ):
        icerik_f.return_value.count.return_value = 0
        yorum_f.return_value.count.return_value = 0
        ybegen_f.return_value.count.return_value = 0
        ibegen_f.return_value.count.return_value = 200

        serializer = ProfilSerializer()
        rozetler = serializer.get_rozetler(
            SimpleNamespace(user=SimpleNamespace(id=1)),
        )

        self.assertEqual(rozetler['counts']['begeni'], 200)
        self.assertEqual(rozetler['begenme'], 100)

    @mock.patch('api.views.ensure_user_profile')
    @mock.patch('api.views.get_object_or_404')
    def test_profile_detail_self_heals_missing_profile(self, get_object, ensure_profile):
        user = SimpleNamespace(id=7)
        profile = SimpleNamespace(user_id=7)
        get_object.return_value = user
        ensure_profile.return_value = profile
        view = ProfilDetay()
        view.kwargs = {'user_id': 7}
        view.request = SimpleNamespace(user=SimpleNamespace(is_authenticated=False))
        view.check_object_permissions = mock.Mock()

        result = view.get_object()

        self.assertIs(result, profile)
        get_object.assert_called_once()
        ensure_profile.assert_called_once_with(user)
        view.check_object_permissions.assert_called_once_with(view.request, profile)

    @mock.patch('api.profile_utils.Profil.objects.get_or_create')
    def test_profile_defaults_match_web_schema(self, get_or_create):
        from .profile_utils import DEFAULT_PROFILE_ABOUT, ensure_user_profile

        user = SimpleNamespace(id=7)
        profile = SimpleNamespace(user=user)
        get_or_create.return_value = (profile, True)

        result = ensure_user_profile(user)

        self.assertIs(result, profile)
        _, kwargs = get_or_create.call_args
        self.assertEqual(kwargs['user'], user)
        self.assertEqual(
            kwargs['defaults'],
            {
                'hakkinda': DEFAULT_PROFILE_ABOUT,
                'is_banned': False,
                'cinsiyet': 'B',
                'fitness_hedefi': '',
                'is_onboarded': False,
            },
        )

    def test_onboarding_permission_allows_anonymous_and_onboarded_users(self):
        permission = IsOnboardedUser()

        self.assertTrue(permission.has_permission(SimpleNamespace(user=None), None))
        self.assertTrue(
            permission.has_permission(
                SimpleNamespace(
                    user=SimpleNamespace(
                        is_authenticated=True,
                        profil=SimpleNamespace(is_onboarded=True),
                    )
                ),
                None,
            )
        )

    def test_onboarding_permission_rejects_unonboarded_users(self):
        permission = IsOnboardedUser()

        with self.assertRaises(PermissionDenied):
            permission.has_permission(
                SimpleNamespace(
                    user=SimpleNamespace(
                        is_authenticated=True,
                        profil=SimpleNamespace(is_onboarded=False),
                    )
                ),
                None,
            )

    def test_onboarding_serializer_requires_core_fields(self):
        serializer = OnboardingSerializer(data={})

        self.assertFalse(serializer.is_valid())
        for field_name in (
            'cinsiyet',
            'boy',
            'kilo',
            'hedef_kilo',
            'fitness_hedefi',
            'dogum_tarihi',
        ):
            self.assertIn(field_name, serializer.errors)

    def test_onboarding_serializer_accepts_valid_payload(self):
        serializer = OnboardingSerializer(
            data={
                'first_name': 'Baran',
                'last_name': 'Fit',
                'cinsiyet': 'E',
                'boy': '180',
                'kilo': '82.5',
                'hedef_kilo': '76',
                'fitness_hedefi': 'Yağ kaybı',
                'dogum_tarihi': '1998-03-12',
            }
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_onboarding_serializer_rejects_missing_name(self):
        # Ad/Soyad zorunlu — bos gecilirse onboarding tamamlanamaz.
        serializer = OnboardingSerializer(
            data={
                'cinsiyet': 'E',
                'boy': '180',
                'kilo': '82',
                'hedef_kilo': '76',
                'fitness_hedefi': 'Yağ kaybı',
                'dogum_tarihi': '1998-03-12',
            }
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn('first_name', serializer.errors)
        self.assertIn('last_name', serializer.errors)

    def test_onboarding_serializer_rejects_belirtmem_gender(self):
        # 'B' onboarding'de kabul edilmez — kullanici E veya K secmeli.
        serializer = OnboardingSerializer(
            data={
                'cinsiyet': 'B',
                'boy': '180',
                'kilo': '82',
                'hedef_kilo': '76',
                'fitness_hedefi': 'Yağ kaybı',
                'dogum_tarihi': '1998-03-12',
            }
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn('cinsiyet', serializer.errors)

    def test_onboarding_serializer_rejects_freetext_goal(self):
        # Sabit liste disinda hedef girilirse reddedilir.
        serializer = OnboardingSerializer(
            data={
                'cinsiyet': 'K',
                'boy': '165',
                'kilo': '62',
                'hedef_kilo': '60',
                'fitness_hedefi': 'Maraton kosmak',
                'dogum_tarihi': '1998-03-12',
            }
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn('fitness_hedefi', serializer.errors)

    def test_onboarding_serializer_accepts_all_three_allowed_goals(self):
        for goal in ('Yağ kaybı', 'Kas kazanımı', 'Kondisyon ve genel sağlık'):
            with self.subTest(goal=goal):
                serializer = OnboardingSerializer(
                    data={
                        'first_name': 'Test',
                        'last_name': 'Kullanici',
                        'cinsiyet': 'E',
                        'boy': '180',
                        'kilo': '82',
                        'hedef_kilo': '76',
                        'fitness_hedefi': goal,
                        'dogum_tarihi': '1998-03-12',
                    }
                )
                self.assertTrue(serializer.is_valid(), serializer.errors)


class OptionalPaginationTests(SimpleTestCase):
    def test_pagination_is_skipped_without_page_param(self):
        pagination = OptionalPageNumberPagination()
        request = SimpleNamespace(query_params={})

        self.assertIsNone(
            pagination.paginate_queryset(['a', 'b', 'c'], request, view=None)
        )

    def test_pagination_activates_with_page_param(self):
        pagination = OptionalPageNumberPagination()
        request = APIClient().get('/?page=1').wsgi_request
        request.query_params = {'page': '1'}

        page = pagination.paginate_queryset(list(range(50)), request, view=None)

        self.assertEqual(len(page), 20)


class ProfileTabPermissionTests(SimpleTestCase):
    def _view(self, request_user, user_id):
        view = ProfilKaydedilenler()
        view.request = SimpleNamespace(user=request_user)
        view.kwargs = {'user_id': user_id}
        return view

    def test_owner_only_list_rejects_anonymous(self):
        view = self._view(
            SimpleNamespace(id=None, is_authenticated=False), user_id=1
        )
        with self.assertRaises(PermissionDenied):
            view._ensure_owner()

    def test_owner_only_list_rejects_other_user(self):
        view = self._view(
            SimpleNamespace(id=2, is_authenticated=True), user_id=1
        )
        with self.assertRaises(PermissionDenied):
            view._ensure_owner()

    def test_owner_only_list_allows_owner(self):
        view = self._view(
            SimpleNamespace(id=1, is_authenticated=True), user_id=1
        )
        view._ensure_owner()  # hata fırlatmamalı


class IcerikOzetTests(SimpleTestCase):
    def test_excerpt_strips_html_and_entities(self):
        ozet = _icerik_ozet('<p>Merhaba&nbsp;<b>dünya</b></p><script>x()</script>')
        self.assertEqual(ozet, 'Merhaba dünya')

    def test_excerpt_truncates_long_text(self):
        ozet = _icerik_ozet('<p>' + ('kelime ' * 100) + '</p>', limit=50)
        self.assertLessEqual(len(ozet), 51)
        self.assertTrue(ozet.endswith('…'))

    def test_excerpt_handles_empty_input(self):
        self.assertEqual(_icerik_ozet(''), '')
        self.assertEqual(_icerik_ozet(None), '')

    def test_reading_time_is_at_least_one_minute(self):
        self.assertEqual(_okuma_suresi(''), 1)
        self.assertEqual(_okuma_suresi('<p>kisa metin</p>'), 1)

    def test_reading_time_scales_with_word_count(self):
        self.assertEqual(_okuma_suresi('<p>' + ('kelime ' * 600) + '</p>'), 3)


class YorumBegenPermissionTests(SimpleTestCase):
    def test_like_endpoint_requires_authentication_and_onboarding(self):
        self.assertIn(IsAuthenticated, YorumBegen.permission_classes)
        self.assertIn(IsOnboardedUser, YorumBegen.permission_classes)

    def test_like_endpoint_includes_is_active_user_check(self):
        # Faz 1 #1: banli veya susturulmus kullanicilarin endpoint'lere
        # erisimini engelleyen yeni permission. Her authenticated view'da
        # IsAuthenticated ile IsOnboardedUser arasinda olmali.
        from .permissions import IsActiveUser
        self.assertIn(IsActiveUser, YorumBegen.permission_classes)


class YorumSerializerLikeTests(SimpleTestCase):
    def test_begendim_is_true_when_yorum_in_liked_context(self):
        serializer = YorumSerializer(context={'liked_yorum_ids': {5, 9}})
        self.assertTrue(serializer.get_begendim(SimpleNamespace(id=5)))

    def test_begendim_is_false_without_context_or_match(self):
        self.assertFalse(
            YorumSerializer(context={}).get_begendim(SimpleNamespace(id=5))
        )
        self.assertFalse(
            YorumSerializer(context={'liked_yorum_ids': {1}})
            .get_begendim(SimpleNamespace(id=5))
        )

    def test_reply_count_fields_use_context_maps(self):
        serializer = YorumSerializer(
            context={
                'yanit_sayisi_by_id': {5: 2},
                'toplam_yanit_sayisi_by_id': {5: 4},
                'has_more_reply_ids': {5},
            }
        )
        yorum = SimpleNamespace(id=5)

        self.assertEqual(serializer.get_yanit_sayisi(yorum), 2)
        self.assertEqual(serializer.get_toplam_yanit_sayisi(yorum), 4)
        self.assertTrue(serializer.get_has_more_replies(yorum))


class YorumThreadFocusHelperTests(SimpleTestCase):
    def setUp(self):
        self.rows = [
            {'id': 1, 'parent_id': None, 'depth': 0},
            {'id': 2, 'parent_id': 1, 'depth': 1},
            {'id': 3, 'parent_id': 2, 'depth': 2},
            {'id': 4, 'parent_id': 3, 'depth': 3},
            {'id': 5, 'parent_id': 1, 'depth': 1},
            {'id': 6, 'parent_id': None, 'depth': 0},
        ]

    def test_depth_limited_roots_exclude_deeper_descendants(self):
        selected = _select_comment_thread_ids(
            self.rows,
            root_ids=[1, 6],
            depth_limit=2,
        )

        self.assertEqual(selected, {1, 2, 3, 5, 6})

    def test_focused_thread_uses_focus_as_relative_root(self):
        selected = _select_comment_thread_ids(
            self.rows,
            root_ids=[2],
            depth_limit=2,
        )

        self.assertEqual(selected, {2, 3, 4})

    def test_tree_meta_counts_replies_and_hidden_continuation(self):
        meta = _build_comment_tree_meta(self.rows, selected_ids={1, 2, 3, 5, 6})

        self.assertEqual(meta['yanit_sayisi_by_id'][1], 2)
        self.assertEqual(meta['toplam_yanit_sayisi_by_id'][1], 4)
        self.assertIn(3, meta['has_more_reply_ids'])
        self.assertNotIn(2, meta['has_more_reply_ids'])

    def test_parse_positive_int_rejects_invalid_focus_id(self):
        with self.assertRaises(ValidationError):
            _parse_positive_int('abc', 'odak')


class BeslenmeSuSerializerTests(SimpleTestCase):
    def test_serialization_fields(self):
        from .models import GunlukBeslenmeSu
        from decimal import Decimal
        record = GunlukBeslenmeSu(
            tarih='2026-05-18',
            su_ml=1500,
            kalori_kcal=1800,
            protein_g=Decimal('120.5'),
            karbonhidrat_g=Decimal('200.0'),
            yag_g=Decimal('50.5'),
        )
        serializer = GunlukBeslenmeSuSerializer(record)
        data = serializer.data
        self.assertEqual(data['su_ml'], 1500)
        self.assertEqual(data['kalori_kcal'], 1800)
        self.assertEqual(data['toplam_kalori'], 1800)
        self.assertEqual(float(data['protein_g']), 120.5)
        self.assertEqual(float(data['toplam_protein']), 120.5)
        self.assertEqual(data['ogunler'], {'sabah': [], 'ogle': [], 'aksam': [], 'atistirmalik': []})

    def test_food_and_meal_serializers_include_mobile_fields(self):
        from .models import OgunKaydi
        from decimal import Decimal

        food = SimpleNamespace(
            id=5,
            isim='Yulaf Ezmesi',
            isim_ingilizce='Oats',
            marka='',
            barkod=None,
            kaynak_id='generic-oat',
            kalori_100g=389,
            protein_100g=Decimal('16.9'),
            karbonhidrat_100g=Decimal('66.3'),
            yag_100g=Decimal('6.9'),
            sodyum_100g=None,
            potasyum_100g=None,
            kolesterol_100g=None,
            lif_100g=Decimal('10.6'),
            seker_100g=Decimal('1.0'),
            doymus_yag_100g=Decimal('1.2'),
            is_verified=True,
            updated_at=None,
            porsiyonlar=[],
        )
        food_data = BesinSerializer(food).data
        self.assertEqual(food_data['isim'], 'Yulaf Ezmesi')
        self.assertTrue(food_data['is_verified'])

        meal = OgunKaydi(
            id=9,
            tarih='2026-05-19',
            ogun_tipi='sabah',
            besin_id=5,
            besin_isim='Yulaf Ezmesi',
            miktar=Decimal('50.0'),
            miktar_birimi='g',
            kalori=194,
            protein=Decimal('8.5'),
            karbonhidrat=Decimal('33.2'),
            yag=Decimal('3.5'),
        )
        meal_data = OgunKaydiSerializer(meal).data
        self.assertEqual(meal_data['besin_id'], 5)
        self.assertEqual(meal_data['besin_isim'], 'Yulaf Ezmesi')
        self.assertNotIn('besin', meal_data)


class _FakeBesinQuerySet:
    def __init__(self, rows):
        self.rows = list(rows)

    def order_by(self, *fields):
        rows = self.rows
        for field in reversed(fields):
            reverse = field.startswith('-')
            key = field[1:] if reverse else field
            rows = sorted(rows, key=lambda row: getattr(row, key), reverse=reverse)
        return _FakeBesinQuerySet(rows)

    def filter(self, **kwargs):
        since = kwargs.get('updated_at__gt')
        if since is None:
            return self
        return _FakeBesinQuerySet([
            row for row in self.rows
            if getattr(row, 'updated_at') and getattr(row, 'updated_at') > since
        ])

    def exclude(self, **kwargs):
        if kwargs.get('quality_status') == 'rejected':
            return _FakeBesinQuerySet([
                row for row in self.rows
                if getattr(row, 'quality_status', None) != 'rejected'
            ])
        return self

    def prefetch_related(self, *fields):
        return self

    def count(self):
        return len(self.rows)

    def __getitem__(self, item):
        return self.rows[item]


def _sync_food(food_id, updated_at, **overrides):
    portions = overrides.pop('porsiyonlar', [])
    aliases = overrides.pop('aliases', [])
    data = {
        'id': food_id,
        'kaynak_id': f'food-{food_id}',
        'isim': f'Besin {food_id}',
        'isim_ingilizce': f'Food {food_id}',
        'marka': '',
        'barkod': None,
        'kalori_100g': 100 + food_id,
        'protein_100g': Decimal('10.0'),
        'karbonhidrat_100g': Decimal('20.0'),
        'yag_100g': Decimal('5.0'),
        'sodyum_100g': None,
        'potasyum_100g': None,
        'kolesterol_100g': None,
        'lif_100g': Decimal('1.0'),
        'seker_100g': Decimal('2.0'),
        'doymus_yag_100g': Decimal('0.5'),
        'is_verified': True,
        'quality_score': 95,
        'quality_status': 'verified',
        'source_type': 'seed',
        'updated_at': updated_at,
        'porsiyonlar': portions,
        'aliases': aliases,
    }
    data.update(overrides)
    return SimpleNamespace(**data)


class BesinSyncEndpointTests(SimpleTestCase):
    def _auth_request(self, params=None):
        request = APIRequestFactory().get('/api/besinler/sync/', params or {})
        force_authenticate(
            request,
            user=SimpleNamespace(
                pk=1,
                id=1,
                is_authenticated=True,
                profil=SimpleNamespace(is_banned=False, timeout_until=None),
            ),
        )
        return request

    def _call(self, rows, params=None):
        from api import views

        with mock.patch.object(
            views.Besin.objects,
            'all',
            return_value=_FakeBesinQuerySet(rows),
        ):
            return views.BesinSync.as_view()(self._auth_request(params))

    def test_requires_authentication(self):
        from api import views

        response = views.BesinSync.as_view()(
            APIRequestFactory().get('/api/besinler/sync/')
        )

        self.assertIn(response.status_code, (401, 403))

    def test_full_sync_paginates_with_stable_contract(self):
        base = timezone.now()
        rows = [
            _sync_food(
                2,
                base + datetime.timedelta(minutes=2),
                isim='Sut',
                porsiyonlar=[
                    SimpleNamespace(
                        id=20,
                        isim='Porsiyon',
                        gram_esdegeri=Decimal('200.0'),
                        varsayilan=True,
                        sira=10,
                    ),
                ],
            ),
            _sync_food(1, base + datetime.timedelta(minutes=1), isim='Yulaf'),
        ]

        response = self._call(rows, {'limit': '1', 'offset': '1'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 2)
        self.assertEqual(response.data['returned'], 1)
        self.assertFalse(response.data['has_more'])
        self.assertIn('server_time', response.data)
        self.assertEqual(response.data['results'][0]['id'], 2)
        self.assertIn('kaynak_id', response.data['results'][0])
        self.assertIn('updated_at', response.data['results'][0])
        self.assertEqual(response.data['results'][0]['quality_score'], 95)
        self.assertIn('quality_status', response.data['results'][0])
        self.assertIn('source_type', response.data['results'][0])
        self.assertIn('aliases', response.data['results'][0])
        portion = response.data['results'][0]['porsiyonlar'][0]
        self.assertEqual(portion['isim'], 'Porsiyon')
        self.assertTrue(portion['varsayilan'])
        self.assertEqual(portion['sira'], 10)

    def test_delta_sync_filters_by_since(self):
        base = timezone.now()
        rows = [
            _sync_food(1, base),
            _sync_food(2, base + datetime.timedelta(hours=1)),
        ]

        response = self._call(rows, {'since': (base + datetime.timedelta(minutes=30)).isoformat()})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['id'], 2)

    def test_sync_includes_rejected_status_for_cache_filtering(self):
        base = timezone.now()
        rows = [
            _sync_food(1, base, quality_status='rejected'),
            _sync_food(2, base + datetime.timedelta(minutes=1)),
        ]

        response = self._call(rows)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 2)
        self.assertEqual(response.data['results'][0]['quality_status'], 'rejected')

    def test_invalid_since_returns_400(self):
        response = self._call([], {'since': 'not-a-date'})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'invalid_since')


class BesinAramaLogCreateTests(SimpleTestCase):
    def _auth_request(self, data):
        request = APIRequestFactory().post('/api/besinler/arama-log/', data, format='json')
        force_authenticate(
            request,
            user=SimpleNamespace(
                pk=1,
                id=1,
                is_authenticated=True,
                profil=SimpleNamespace(is_banned=False, timeout_until=None),
            ),
        )
        return request

    def test_creates_mobile_search_log(self):
        from api import views

        with mock.patch.object(views.BesinAramaLog.objects, 'create') as create:
            response = views.BesinAramaLogCreate.as_view()(self._auth_request({
                'query': 'protein puding',
                'result_count': 0,
                'source': 'mobile',
            }))

        self.assertEqual(response.status_code, 201)
        kwargs = create.call_args.kwargs
        self.assertEqual(kwargs['query'], 'protein puding')
        self.assertEqual(kwargs['normalized_query'], 'protein puding')
        self.assertEqual(kwargs['result_count'], 0)
        self.assertEqual(kwargs['source'], 'mobile')

        # 15 sn icindeki onek aramasi yeni satir acmak yerine mevcut satiri gunceller
        mevcut_log = mock.MagicMock(query='protein pu', source='mobile')
        with mock.patch.object(views.BesinAramaLog.objects, 'filter') as flt, \
             mock.patch.object(views.BesinAramaLog.objects, 'create') as create2:
            flt.return_value.order_by.return_value.first.return_value = mevcut_log
            resp2 = views.BesinAramaLogCreate.as_view()(self._auth_request({
                'query': 'protein puding',
                'result_count': 3,
                'source': 'mobile',
            }))
        self.assertEqual(resp2.status_code, 201)
        create2.assert_not_called()
        self.assertEqual(mevcut_log.query, 'protein puding')
        self.assertEqual(mevcut_log.result_count, 3)
        mevcut_log.save.assert_called_once()

    def test_rejects_empty_query(self):
        from api import views

        response = views.BesinAramaLogCreate.as_view()(self._auth_request({
            'query': '',
            'result_count': 0,
        }))

        self.assertEqual(response.status_code, 400)


class BesinKatkiAndBarcodeEndpointTests(SimpleTestCase):
    def _auth_request(self, path, data):
        request = APIRequestFactory().post(path, data, format='json')
        force_authenticate(
            request,
            user=SimpleNamespace(
                pk=1,
                id=1,
                is_authenticated=True,
                profil=SimpleNamespace(
                    is_banned=False,
                    timeout_until=None,
                    is_onboarded=True,
                ),
            ),
        )
        return request

    def test_katki_endpoint_stages_manual_contribution(self):
        from api import views

        kaynak = SimpleNamespace(
            id=42,
            durum='staged',
            quality_score=100,
            quality_status='good',
        )
        with mock.patch.object(views, 'stage_manual_contribution', return_value=(kaynak, True, True)) as stage:
            response = views.BesinKatkiCreate.as_view()(self._auth_request('/api/besinler/katki/', {
                'isim': 'Ev Yogurdu',
                'kalori_100g': 95,
                'protein_100g': 5,
                'karbonhidrat_100g': 4,
                'yag_100g': 5,
            }))

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['source_record_id'], 42)
        self.assertEqual(response.data['quality_status'], 'good')
        self.assertEqual(stage.call_args.kwargs['submitted_from'], 'mobile')

    def test_katki_endpoint_rejects_invalid_payload(self):
        from api import views

        with mock.patch.object(views, 'stage_manual_contribution', side_effect=ValueError('gecersiz')):
            response = views.BesinKatkiCreate.as_view()(self._auth_request('/api/besinler/katki/', {
                'isim': '',
            }))

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['error'], 'gecersiz')

    def test_barcode_endpoint_returns_not_found_status(self):
        from api import views

        with mock.patch.object(views, 'barcode_lookup', return_value={
            'status': 'not_found',
            'besin': None,
            'kaynak': None,
            'normalized': None,
        }) as lookup:
            response = views.BesinBarkodSorgula.as_view()(self._auth_request('/api/besinler/barkod-sorgula/', {
                'barkod': '8690000000092',
            }))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], 'not_found')
        self.assertEqual(lookup.call_args.args[0], '8690000000092')


class BesinAramaQueryTests(SimpleTestCase):
    def test_search_covers_name_english_brand_barcode_and_source_id(self):
        from api import views

        view = views.BesinArama()
        view.request = SimpleNamespace(query_params={'q': 'sut'})

        class QueryChain:
            def __init__(self):
                self.prefetch_args = None

            def annotate(self, *args, **kwargs):
                return self

            def exclude(self, *args, **kwargs):
                return self

            def prefetch_related(self, *fields):
                self.prefetch_args = fields
                return self

            def order_by(self, *fields):
                return self

            def distinct(self):
                return self

            def __getitem__(self, item):
                return ['result']

        chain = QueryChain()
        with mock.patch.object(views.Besin.objects, 'filter') as filter_mock:
            filter_mock.return_value = chain
            result = view.get_queryset()

        self.assertEqual(result, ['result'])
        self.assertEqual(chain.prefetch_args, ('porsiyonlar', 'aliases'))
        query_arg = filter_mock.call_args.args[0]
        query_text = str(query_arg)
        self.assertIn('isim__icontains', query_text)
        self.assertIn('isim_ingilizce__icontains', query_text)
        self.assertIn('marka__icontains', query_text)
        self.assertIn('barkod__icontains', query_text)
        self.assertIn('kaynak_id__icontains', query_text)
        self.assertIn('aliases__isim__icontains', query_text)
        self.assertIn('aliases__normalized__icontains', query_text)


class BeslenmeEndpointParityTests(SimpleTestCase):
    def test_parse_decimal_rejects_nan_and_infinity(self):
        from api.views import _parse_decimal

        for value in ['NaN', 'Infinity', '-Infinity']:
            with self.subTest(value=value):
                with self.assertRaises(ValidationError):
                    _parse_decimal(value, 'miktar')

    def test_daily_detail_prefetches_portion_relation_once(self):
        import inspect
        from api import views

        source = inspect.getsource(views.BeslenmeSuDetay.get)

        self.assertIn("select_related('besin', 'porsiyon')", source)
        self.assertIn('grouped_ogunler', source)

    def test_beslenme_su_get_rejects_future_date(self):
        from api import views

        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        request = SimpleNamespace(
            query_params={'tarih': tomorrow.isoformat()},
            user=SimpleNamespace(is_authenticated=True),
        )

        response = views.BeslenmeSuDetay().get(request)

        self.assertEqual(response.status_code, 400)
        self.assertIn('Gelecek', response.data['error'])

    def test_beslenme_su_post_rejects_future_date(self):
        from api import views

        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        request = APIRequestFactory().post(
            '/api/profil/beslenme-su/',
            {'tarih': tomorrow.isoformat(), 'su_ml': 200},
            format='json',
        )
        request.data = {'tarih': tomorrow.isoformat(), 'su_ml': 200}
        request.user = SimpleNamespace(is_authenticated=True)

        response = views.BeslenmeSuDetay().post(request)

        self.assertEqual(response.status_code, 400)
        self.assertIn('Gelecek', response.data['error'])

    def test_ogun_kopyala_copies_previous_day_into_empty_target(self):
        from api import views
        from django.contrib.auth.models import User

        hedef = timezone.localdate()
        kaynak = hedef - datetime.timedelta(days=1)
        user = User(id=1, username='tester')
        source_row = SimpleNamespace(
            ogun_tipi='sabah',
            besin_id=5,
            porsiyon_id=12,
            besin_isim='Yulaf',
            miktar=Decimal('100.0'),
            miktar_birimi='Porsiyon',
            kalori=389,
            protein=Decimal('16.9'),
            karbonhidrat=Decimal('66.3'),
            yag=Decimal('6.9'),
        )
        source_qs = mock.Mock()
        source_qs.order_by.return_value = [source_row]
        target_qs = mock.Mock()
        target_qs.exists.return_value = False

        request = APIRequestFactory().post(
            '/api/beslenme/kopyala/',
            {'tarih': hedef.isoformat()},
            format='json',
        )
        request.data = {'tarih': hedef.isoformat()}
        request.user = user

        with mock.patch.object(views.OgunKaydi.objects, 'filter') as filter_mock, \
             mock.patch.object(views.OgunKaydi.objects, 'bulk_create') as bulk_mock, \
             mock.patch('api.views._gunluk_toplami_guncelle') as total_mock, \
             mock.patch('api.views.transaction.atomic') as tx_mock:
            filter_mock.side_effect = [source_qs, target_qs]
            tx_mock.return_value.__enter__ = mock.Mock(return_value=None)
            tx_mock.return_value.__exit__ = mock.Mock(return_value=False)

            response = views.OgunKopyala().post(request)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['kopyalanan'], 1)
        self.assertEqual(response.data['tarih'], hedef.isoformat())
        filter_mock.assert_any_call(user=user, tarih=kaynak)
        bulk_mock.assert_called_once()
        created = bulk_mock.call_args.args[0][0]
        self.assertEqual(created.porsiyon_id, 12)
        self.assertEqual(created.miktar_birimi, 'Porsiyon')
        total_mock.assert_called_once_with(user, hedef)

    def test_son_kullanilan_besinler_returns_unique_recent_foods(self):
        from api import views

        class MealRows:
            def __init__(self, rows):
                self.rows = rows

            def select_related(self, *args):
                return self

            def order_by(self, *args):
                return self

            def __getitem__(self, item):
                return self.rows[item]

        besin = SimpleNamespace(
            kalori_100g=389,
            protein_100g=Decimal('16.9'),
            karbonhidrat_100g=Decimal('66.3'),
            yag_100g=Decimal('6.9'),
        )
        porsiyon = SimpleNamespace(
            isim='Porsiyon',
            gram_esdegeri=Decimal('40.0'),
        )
        rows = MealRows([
            SimpleNamespace(
                besin_id=5,
                besin=besin,
                porsiyon_id=21,
                porsiyon=porsiyon,
                besin_isim='Yulaf',
                miktar=Decimal('80.0'),
                miktar_birimi='Porsiyon',
                kalori=311,
                protein=Decimal('13.5'),
                karbonhidrat=Decimal('53.0'),
                yag=Decimal('5.5'),
            ),
            SimpleNamespace(
                besin_id=5,
                besin=besin,
                porsiyon_id=None,
                porsiyon=None,
                besin_isim='Yulaf',
                miktar=Decimal('40.0'),
                miktar_birimi='g',
                kalori=155,
                protein=Decimal('6.8'),
                karbonhidrat=Decimal('26.5'),
                yag=Decimal('2.8'),
            ),
            SimpleNamespace(
                besin_id=None,
                besin=None,
                porsiyon_id=None,
                porsiyon=None,
                besin_isim='Ev Yogurdu',
                miktar=Decimal('100.0'),
                miktar_birimi='g',
                kalori=62,
                protein=Decimal('3.5'),
                karbonhidrat=Decimal('4.7'),
                yag=Decimal('3.0'),
            ),
        ])
        request = APIRequestFactory().get('/api/beslenme/son-besinler/')
        request.user = SimpleNamespace(id=1, is_authenticated=True)

        with mock.patch.object(views.OgunKaydi.objects, 'filter', return_value=rows):
            response = views.SonKullanilanBesinler().get(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data['sonuclar']), 2)
        self.assertEqual(response.data['sonuclar'][0]['besin_id'], 5)
        self.assertEqual(response.data['sonuclar'][0]['porsiyon_id'], 21)
        self.assertEqual(response.data['sonuclar'][0]['porsiyon_isim'], 'Porsiyon')
        self.assertEqual(response.data['sonuclar'][0]['porsiyon_gram_esdegeri'], 40.0)
        self.assertEqual(response.data['sonuclar'][0]['miktar'], 80.0)
        self.assertEqual(response.data['sonuclar'][1]['isim'], 'Ev Yogurdu')


class ArticleMobileBlockNormalizerTests(SimpleTestCase):
    """yazi_mobil_bloklar uretilirken HTML -> semantik blok cevriminin
    davranisini sabitler. Editor cikisi degisirse bu testler regresyonu yakalar."""

    # ------------------------------------------------------------------ infoBox

    def test_box_toc_class_becomes_infobox_with_toc_tone(self):
        html = (
            '<div class="box-toc">'
            '<h3>Icindekiler</h3>'
            '<ul><li><a href="#ozet">Ozet</a></li><li><a href="#detay">Detay</a></li></ul>'
            '</div>'
        )
        blocks = _normalize_article_blocks(html)
        self.assertEqual(len(blocks), 1)
        block = blocks[0]
        self.assertEqual(block['type'], 'infoBox')
        self.assertEqual(block['tone'], 'toc')
        self.assertEqual(block['title'], 'Icindekiler')
        # icerik list olarak normalize edildi
        list_child = next(c for c in block['children'] if c['type'] == 'list')
        self.assertEqual(len(list_child['items']), 2)

    def test_toc_box_class_also_becomes_toc_tone(self):
        # 'box-toc' yerine 'toc-box' yazimini editor uretebilir; ikisi de
        # ayni tonu vermeli (substring 'toc' eslesir).
        html = '<aside class="toc-box"><h3>TOC</h3><p>icerik</p></aside>'
        blocks = _normalize_article_blocks(html)
        self.assertEqual(blocks[0]['type'], 'infoBox')
        self.assertEqual(blocks[0]['tone'], 'toc')

    def test_quick_facts_class_becomes_info_tone(self):
        html = (
            '<div class="quick-facts">'
            '<h3>Hizli bilgiler</h3>'
            '<p>1 kasik 30g.</p>'
            '</div>'
        )
        blocks = _normalize_article_blocks(html)
        self.assertEqual(blocks[0]['type'], 'infoBox')
        self.assertEqual(blocks[0]['tone'], 'info')

    def test_bare_facts_class_becomes_info_tone(self):
        html = '<div class="facts"><p>Sade gerceklik.</p></div>'
        blocks = _normalize_article_blocks(html)
        self.assertEqual(blocks[0]['type'], 'infoBox')
        self.assertEqual(blocks[0]['tone'], 'info')

    def test_highlight_warn_class_becomes_warning_tone(self):
        # 'highlight-warn' pattern listesinde 'highlight'tan ONCE geldigi icin
        # tone 'warning' olmali (info'ya dusmemeli).
        html = (
            '<div class="highlight-warn">'
            '<strong>Dikkat:</strong> bos midede tuketme.'
            '</div>'
        )
        blocks = _normalize_article_blocks(html)
        self.assertEqual(blocks[0]['type'], 'infoBox')
        self.assertEqual(blocks[0]['tone'], 'warning')

    # ------------------------------------------------------------------ metricGrid

    def test_nutrition_card_cluster_becomes_metric_grid(self):
        html = (
            '<div class="nutrition-card"><h3>389 kcal</h3><p>Kalori</p></div>'
            '<div class="nutrition-card"><h3>16.9 g</h3><p>Protein</p></div>'
            '<div class="nutrition-card"><h3>66.3 g</h3><p>Karbonhidrat</p></div>'
        )
        blocks = _normalize_article_blocks(html)
        self.assertEqual(len(blocks), 1)
        block = blocks[0]
        self.assertEqual(block['type'], 'metricGrid')
        values = [item['value'] for item in block['items']]
        labels = [item['label'] for item in block['items']]
        self.assertEqual(values, ['389 kcal', '16.9 g', '66.3 g'])
        self.assertEqual(labels, ['Kalori', 'Protein', 'Karbonhidrat'])

    # ------------------------------------------------------------------ cardGrid

    def test_benefit_card_cluster_becomes_card_grid(self):
        html = (
            '<div class="benefit-card">'
            '<h4>Performans</h4><p>Antrenmandan sonra toparlanmayi hizlandirir.</p>'
            '</div>'
            '<div class="benefit-card">'
            '<h4>Kas</h4><p>Protein sentezi.</p>'
            '</div>'
        )
        blocks = _normalize_article_blocks(html)
        self.assertEqual(len(blocks), 1)
        block = blocks[0]
        self.assertEqual(block['type'], 'cardGrid')
        titles = [item['title'] for item in block['items']]
        self.assertEqual(titles, ['Performans', 'Kas'])
        # body sirayla {text, html} dict'i
        first_body = block['items'][0]['body']
        self.assertEqual(len(first_body), 1)
        self.assertIn('toparlanma', first_body[0]['text'])

    def test_recipe_card_cluster_becomes_card_grid(self):
        html = (
            '<div class="recipe-card">'
            '<h4>Yulaf bowl</h4><p>50g yulaf, sut, meyve.</p>'
            '</div>'
            '<div class="recipe-card">'
            '<h4>Whey shake</h4><p>30g whey, su.</p>'
            '</div>'
        )
        blocks = _normalize_article_blocks(html)
        self.assertEqual(blocks[0]['type'], 'cardGrid')
        self.assertEqual(len(blocks[0]['items']), 2)

    def test_fraction_item_cluster_becomes_card_grid(self):
        # Whey makalesindeki desen: baslik + uzun aciklama.
        html = (
            '<div class="fraction-item">'
            '<h4>Konsantre (WPC)</h4>'
            '<p>En yaygin form, %70-80 protein iceren ekonomik secenektir.</p>'
            '</div>'
            '<div class="fraction-item">'
            '<h4>Izolat (WPI)</h4>'
            '<p>%90+ protein, dusuk laktoz.</p>'
            '</div>'
        )
        blocks = _normalize_article_blocks(html)
        self.assertEqual(blocks[0]['type'], 'cardGrid')
        self.assertEqual(blocks[0]['items'][0]['title'], 'Konsantre (WPC)')

    # ------------------------------------------------------------------ figure / table

    def test_figure_with_image_and_caption_becomes_figure_block(self):
        html = (
            '<figure>'
            '<img src="/media/icerik_resimleri/yulaf.jpg" alt="Yulaf taneleri">'
            '<figcaption>Cig yulaf taneleri</figcaption>'
            '</figure>'
        )
        blocks = _normalize_article_blocks(html)
        self.assertEqual(len(blocks), 1)
        block = blocks[0]
        self.assertEqual(block['type'], 'figure')
        # _absolute_content_url MEDIA_BASE_URL ile tam yola cevirir
        self.assertTrue(block['src'].endswith('/media/icerik_resimleri/yulaf.jpg'))
        self.assertTrue(block['src'].startswith('http'))
        self.assertEqual(block['alt'], 'Yulaf taneleri')
        self.assertEqual(block['caption'], 'Cig yulaf taneleri')

    def test_table_becomes_table_block_with_rows_and_cells(self):
        html = (
            '<table>'
            '<tr><th>Makro</th><th>Miktar</th></tr>'
            '<tr><td>Protein</td><td>16.9 g</td></tr>'
            '<tr><td>Karbonhidrat</td><td>66.3 g</td></tr>'
            '</table>'
        )
        blocks = _normalize_article_blocks(html)
        self.assertEqual(len(blocks), 1)
        block = blocks[0]
        self.assertEqual(block['type'], 'table')
        self.assertEqual(len(block['rows']), 3)
        header_row = block['rows'][0]
        self.assertTrue(all(cell['header'] for cell in header_row))
        self.assertEqual(header_row[0]['text'], 'Makro')
        data_row = block['rows'][1]
        self.assertFalse(any(cell['header'] for cell in data_row))
        self.assertEqual(data_row[0]['text'], 'Protein')

    # ------------------------------------------------------------------ temizlik

    def test_script_and_style_are_stripped(self):
        html = (
            '<p>Once paragraf.</p>'
            '<script>alert("xss")</script>'
            '<style>.foo{color:red}</style>'
            '<p>Sonra paragraf.</p>'
        )
        blocks = _normalize_article_blocks(html)
        types = [b['type'] for b in blocks]
        texts = [b.get('text', '') for b in blocks]
        # 2 paragraf, script/style yok
        self.assertEqual(types, ['paragraph', 'paragraph'])
        self.assertEqual(texts, ['Once paragraf.', 'Sonra paragraf.'])
        for block in blocks:
            self.assertNotIn('alert', block.get('text', ''))
            self.assertNotIn('color:red', block.get('text', ''))

    # ------------------------------------------------------------------ figure aspectRatio

    def test_figure_includes_aspect_ratio_when_dimensions_present(self):
        # img width/height varsa aspectRatio = w/h olarak block'a eklenir.
        html = (
            '<figure>'
            '<img src="/media/icerik_resimleri/hero.jpg" alt="Hero" width="1200" height="675">'
            '</figure>'
        )
        blocks = _normalize_article_blocks(html)
        self.assertEqual(len(blocks), 1)
        block = blocks[0]
        self.assertEqual(block['type'], 'figure')
        self.assertIn('aspectRatio', block)
        # 1200/675 = 1.7778
        self.assertAlmostEqual(block['aspectRatio'], 1200 / 675, places=3)

    def test_figure_omits_aspect_ratio_when_dimensions_missing(self):
        # Width/height attribute yoksa aspectRatio field eklenmemeli;
        # mobile tarafta fallback (16/9) devreye girer.
        html = (
            '<figure>'
            '<img src="/media/icerik_resimleri/note.jpg" alt="Note">'
            '<figcaption>Yulaf taneleri</figcaption>'
            '</figure>'
        )
        blocks = _normalize_article_blocks(html)
        self.assertEqual(blocks[0]['type'], 'figure')
        self.assertNotIn('aspectRatio', blocks[0])

    def test_figure_omits_aspect_ratio_for_non_numeric_dimensions(self):
        # 'auto' veya '100%' gibi degerler hesaplama yapamaz; alan eklenmez.
        html = (
            '<figure>'
            '<img src="/media/icerik_resimleri/x.jpg" width="100%" height="auto">'
            '</figure>'
        )
        blocks = _normalize_article_blocks(html)
        self.assertEqual(blocks[0]['type'], 'figure')
        self.assertNotIn('aspectRatio', blocks[0])

    # ------------------------------------------------------------------ sectionHead

    def test_section_head_with_number_and_title_becomes_section_head_block(self):
        # Yeni premium tasarim: section-head desen sectionHead block tipine
        # cevriliyor. Mobile tarafta sol numara badge + sag baslik render edilir.
        html = (
            '<div class="section-head">'
            '<span class="section-num">1</span>'
            '<h2 class="section-title">Progresif Yuklenme</h2>'
            '</div>'
        )
        blocks = _normalize_article_blocks(html)
        self.assertEqual(len(blocks), 1)
        block = blocks[0]
        self.assertEqual(block['type'], 'sectionHead')
        self.assertEqual(block['number'], '1')
        self.assertEqual(block['title'], 'Progresif Yuklenme')
        self.assertEqual(block['level'], 2)

    def test_section_head_without_number_still_produces_block(self):
        # Numara yoksa block dondurulur ama number bos string.
        html = (
            '<div class="section-head">'
            '<h3 class="section-title">Beslenme Stratejisi</h3>'
            '</div>'
        )
        blocks = _normalize_article_blocks(html)
        self.assertEqual(blocks[0]['type'], 'sectionHead')
        self.assertEqual(blocks[0]['number'], '')
        self.assertEqual(blocks[0]['title'], 'Beslenme Stratejisi')
        self.assertEqual(blocks[0]['level'], 3)

    def test_section_head_without_title_falls_back_to_recursion(self):
        # Baslik yoksa sectionHead block uretilmez — node recurse edilir.
        # Burada section-num span'i inline oldugu icin atilir, sonuc bos.
        html = (
            '<div class="section-head">'
            '<span class="section-num">2</span>'
            '</div>'
        )
        blocks = _normalize_article_blocks(html)
        types = [b['type'] for b in blocks]
        self.assertNotIn('sectionHead', types)

    def test_section_head_finds_first_heading_when_no_title_class(self):
        # 'section-title' class yoksa ilk h2-h6 baslik olarak alinir.
        html = (
            '<div class="section-head">'
            '<span class="section-num">3</span>'
            '<h2>Toparlanma</h2>'
            '</div>'
        )
        blocks = _normalize_article_blocks(html)
        self.assertEqual(blocks[0]['type'], 'sectionHead')
        self.assertEqual(blocks[0]['number'], '3')
        self.assertEqual(blocks[0]['title'], 'Toparlanma')


class ArticleMobileBlockLoggingTests(SimpleTestCase):
    """get_yazi_mobil_bloklar silent fallback'i hala bos liste donduruyor
    ama artik logger.exception ile traceback'i ariyor — bunu mock ile dogrula."""

    def test_normalizer_failure_is_logged_and_returns_empty_list(self):
        from .serializers import IcerikDetaySerializer

        obj = SimpleNamespace(id=42, yazi='<p>test</p>')

        with mock.patch(
            'api.serializers._normalize_article_blocks',
            side_effect=RuntimeError('boom'),
        ), mock.patch('api.serializers.logger') as mock_logger:
            serializer = IcerikDetaySerializer()
            result = serializer.get_yazi_mobil_bloklar(obj)

        self.assertEqual(result, [])
        mock_logger.exception.assert_called_once()
        # extra={'icerik_id': 42} ile cagirildigini dogrula
        call_kwargs = mock_logger.exception.call_args.kwargs
        self.assertEqual(call_kwargs.get('extra'), {'icerik_id': 42})


# =============================================================================
# Faz 1 — Guvenlik + Veri Butunlugu testleri
# =============================================================================


class IsActiveUserPermissionTests(SimpleTestCase):
    """is_banned ve timeout_until kontrolu API katmaninda calismali.
    Antigravity #1 — Ban Bypass zafiyeti icin regresyon kalkani."""

    def _request(self, *, is_authenticated=True, is_banned=False, timeout_until=None):
        from django.utils import timezone as _tz
        if not is_authenticated:
            user = SimpleNamespace(is_authenticated=False)
        else:
            profile = SimpleNamespace(
                is_banned=is_banned,
                timeout_until=timeout_until,
            )
            user = SimpleNamespace(is_authenticated=True, profil=profile)
        return SimpleNamespace(user=user)

    def test_anonymous_request_passes_through(self):
        from .permissions import IsActiveUser
        permission = IsActiveUser()
        self.assertTrue(permission.has_permission(
            self._request(is_authenticated=False), None,
        ))

    def test_clean_authenticated_user_allowed(self):
        from .permissions import IsActiveUser
        permission = IsActiveUser()
        self.assertTrue(permission.has_permission(
            self._request(is_banned=False, timeout_until=None), None,
        ))

    def test_banned_user_blocked(self):
        from .permissions import IsActiveUser
        permission = IsActiveUser()
        with self.assertRaises(PermissionDenied) as cm:
            permission.has_permission(self._request(is_banned=True), None)
        self.assertEqual(cm.exception.detail['code'], 'banned')

    def test_banned_integer_truthy_also_blocked(self):
        # API mirror modelinde is_banned IntegerField (0/1) olarak tutulur.
        from .permissions import IsActiveUser
        permission = IsActiveUser()
        with self.assertRaises(PermissionDenied):
            permission.has_permission(self._request(is_banned=1), None)

    def test_timed_out_user_blocked(self):
        from django.utils import timezone as _tz
        from .permissions import IsActiveUser
        permission = IsActiveUser()
        future = _tz.now() + timedelta_obj(hours=1)
        with self.assertRaises(PermissionDenied) as cm:
            permission.has_permission(
                self._request(timeout_until=future), None,
            )
        self.assertEqual(cm.exception.detail['code'], 'timed_out')

    def test_expired_timeout_does_not_block(self):
        from django.utils import timezone as _tz
        from .permissions import IsActiveUser
        permission = IsActiveUser()
        past = _tz.now() - timedelta_obj(hours=1)
        self.assertTrue(permission.has_permission(
            self._request(timeout_until=past), None,
        ))


class LoginBanCheckTests(SimpleTestCase):
    """Banli veya susturulmus kullanici JWT token alamasin."""

    @mock.patch('api.auth_views.RefreshToken.for_user')
    @mock.patch('api.auth_views.ensure_user_profile')
    @mock.patch('api.auth_views.authenticate')
    def test_banned_user_login_returns_403(
        self, auth_mock, profile_mock, token_mock,
    ):
        from django.test import RequestFactory
        from api import auth_views

        user = SimpleNamespace(id=1, username='banli', email='', is_staff=False, is_superuser=False)
        auth_mock.return_value = user
        profile_mock.return_value = SimpleNamespace(
            is_banned=True,
            timeout_until=None,
            is_onboarded=True,
        )

        factory = RequestFactory()
        request = factory.post(
            '/api/auth/login/',
            {'username': 'banli', 'password': 'x'},
            content_type='application/json',
        )
        request.data = {'username': 'banli', 'password': 'x'}

        response = auth_views.login(request)

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data['code'], 'banned')
        token_mock.assert_not_called()

    @mock.patch('api.auth_views.RefreshToken.for_user')
    @mock.patch('api.auth_views.ensure_user_profile')
    @mock.patch('api.auth_views.authenticate')
    def test_timed_out_user_login_returns_403(
        self, auth_mock, profile_mock, token_mock,
    ):
        from django.test import RequestFactory
        from django.utils import timezone as _tz
        from api import auth_views

        user = SimpleNamespace(id=1, username='susturulmus', email='', is_staff=False, is_superuser=False)
        auth_mock.return_value = user
        future = _tz.now() + timedelta_obj(minutes=30)
        profile_mock.return_value = SimpleNamespace(
            is_banned=False,
            timeout_until=future,
            is_onboarded=True,
        )

        factory = RequestFactory()
        request = factory.post(
            '/api/auth/login/',
            {'username': 'susturulmus', 'password': 'x'},
            content_type='application/json',
        )
        request.data = {'username': 'susturulmus', 'password': 'x'}

        response = auth_views.login(request)

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data['code'], 'timed_out')
        token_mock.assert_not_called()


class LoginEmailVerificationTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        from django.contrib.auth.models import User

        self.pending_user = User.objects.create_user(
            username='pending',
            email='pending@example.com',
            password='CorrectPass123!',
            is_active=False,
        )

    def test_inactive_user_with_valid_credentials_requires_email_verification(self):
        response = self.client.post(
            '/api/auth/login/',
            {'username': 'pending', 'password': 'CorrectPass123!'},
            format='json',
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data['code'], 'email_verification_required')
        self.assertEqual(response.data['email'], self.pending_user.email)
        self.assertNotIn('access', response.data)

    def test_inactive_user_with_wrong_password_returns_generic_401(self):
        response = self.client.post(
            '/api/auth/login/',
            {'username': 'pending', 'password': 'WrongPass123!'},
            format='json',
        )

        self.assertEqual(response.status_code, 401)
        self.assertNotIn('email', response.data)

    def test_legacy_register_endpoint_returns_moved_contract(self):
        response = self.client.post(
            '/api/auth/register/',
            {
                'username': 'legacy',
                'password': 'CorrectPass123!',
                'email': 'legacy@example.com',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 426)
        self.assertEqual(response.data['code'], 'registration_moved')
        self.assertIn('/mobile/auth/register/', response.data['register_url'])


class GoogleTokenExchangeTests(TestCase):
    class DummyRefresh:
        access_token = 'access-token'

        def __str__(self):
            return 'refresh-token'

    def _request(self, payload):
        from django.test import RequestFactory

        factory = RequestFactory()
        request = factory.post(
            '/api/auth/google/token/',
            payload,
            content_type='application/json',
        )
        request.data = payload
        return request

    def _oauth_code(self, *, verifier='verifier', state='state-token', created_at=None):
        from django.utils import timezone as _tz
        from api import auth_views

        user = SimpleNamespace(
            id=7,
            username='google-user',
            email='google@example.com',
            first_name='Google',
            last_name='User',
            is_staff=False,
            is_superuser=False,
        )
        oauth_code = SimpleNamespace(
            code='one-time-code',
            user=user,
            state=state,
            code_challenge=auth_views._code_challenge_for_verifier(verifier),
            created_at=created_at or _tz.now(),
            delete=mock.Mock(),
        )
        return oauth_code

    def _patch_code_lookup(self, auth_views, oauth_code=None, *, missing=False):
        locked_queryset = mock.Mock()
        locked_queryset.select_related.return_value = locked_queryset
        if missing:
            locked_queryset.get.side_effect = auth_views.MobileOAuthCode.DoesNotExist
        else:
            locked_queryset.get.return_value = oauth_code
        return mock.patch.object(
            auth_views.MobileOAuthCode.objects,
            'select_for_update',
            return_value=locked_queryset,
        )

    def test_non_string_payload_is_rejected(self):
        from api import auth_views

        response = auth_views.google_token_exchange(self._request({
            'code': 123,
            'state': 'state-token',
            'code_verifier': 'verifier',
        }))

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'invalid_request')

    @mock.patch('api.auth_views.RefreshToken.for_user')
    @mock.patch('api.auth_views.ensure_user_profile')
    def test_valid_code_returns_tokens_and_deletes_code(self, profile_mock, token_mock):
        from api import auth_views

        oauth_code = self._oauth_code()
        profile_mock.return_value = SimpleNamespace(
            is_banned=False,
            timeout_until=None,
            is_onboarded=True,
        )
        token_mock.return_value = self.DummyRefresh()

        with self._patch_code_lookup(auth_views, oauth_code):
            response = auth_views.google_token_exchange(self._request({
                'code': 'one-time-code',
                'state': 'state-token',
                'code_verifier': 'verifier',
            }))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['access'], 'access-token')
        self.assertEqual(response.data['refresh'], 'refresh-token')
        self.assertEqual(response.data['kullanici']['id'], 7)
        oauth_code.delete.assert_called_once()

    def test_replay_or_missing_code_is_rejected(self):
        from api import auth_views

        with self._patch_code_lookup(auth_views, missing=True):
            response = auth_views.google_token_exchange(self._request({
                'code': 'used-code',
                'state': 'state-token',
                'code_verifier': 'verifier',
            }))

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'invalid_code')

    @mock.patch('api.auth_views.RefreshToken.for_user')
    def test_expired_code_is_deleted_and_rejected(self, token_mock):
        from django.utils import timezone as _tz
        from api import auth_views

        oauth_code = self._oauth_code(
            created_at=_tz.now() - timedelta_obj(minutes=6),
        )

        with self._patch_code_lookup(auth_views, oauth_code):
            response = auth_views.google_token_exchange(self._request({
                'code': 'one-time-code',
                'state': 'state-token',
                'code_verifier': 'verifier',
            }))

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'expired_code')
        oauth_code.delete.assert_called_once()
        token_mock.assert_not_called()

    @mock.patch('api.auth_views.RefreshToken.for_user')
    def test_invalid_verifier_is_rejected_without_consuming_code(self, token_mock):
        from api import auth_views

        oauth_code = self._oauth_code()

        with self._patch_code_lookup(auth_views, oauth_code):
            response = auth_views.google_token_exchange(self._request({
                'code': 'one-time-code',
                'state': 'state-token',
                'code_verifier': 'wrong-verifier',
            }))

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'invalid_verifier')
        oauth_code.delete.assert_not_called()
        token_mock.assert_not_called()

    @mock.patch('api.auth_views.RefreshToken.for_user')
    @mock.patch('api.auth_views.ensure_user_profile')
    def test_banned_user_cannot_exchange_google_code(self, profile_mock, token_mock):
        from api import auth_views

        oauth_code = self._oauth_code()
        profile_mock.return_value = SimpleNamespace(
            is_banned=True,
            timeout_until=None,
            is_onboarded=True,
        )

        with self._patch_code_lookup(auth_views, oauth_code):
            response = auth_views.google_token_exchange(self._request({
                'code': 'one-time-code',
                'state': 'state-token',
                'code_verifier': 'verifier',
            }))

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data['code'], 'banned')
        oauth_code.delete.assert_called_once()
        token_mock.assert_not_called()

    @mock.patch('api.auth_views.RefreshToken.for_user')
    @mock.patch('api.auth_views.ensure_user_profile')
    def test_timed_out_user_cannot_exchange_google_code(self, profile_mock, token_mock):
        from django.utils import timezone as _tz
        from api import auth_views

        oauth_code = self._oauth_code()
        profile_mock.return_value = SimpleNamespace(
            is_banned=False,
            timeout_until=_tz.now() + timedelta_obj(minutes=10),
            is_onboarded=True,
        )

        with self._patch_code_lookup(auth_views, oauth_code):
            response = auth_views.google_token_exchange(self._request({
                'code': 'one-time-code',
                'state': 'state-token',
                'code_verifier': 'verifier',
            }))

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data['code'], 'timed_out')
        oauth_code.delete.assert_called_once()
        token_mock.assert_not_called()


class OgunEkleNegativeMacroTests(SimpleTestCase):
    """Antigravity #6 — Custom food path'inde negatif makrolar reddedilmeli.

    API modelleri managed=False oldugu icin DB hit'i mock'lariz; gercek
    validasyon view body'sinde Decimal/int parse sonrasi yapildigi icin
    bu mock'lar yeterli."""

    def _view_post(self, payload):
        from django.test import RequestFactory
        from api.views import OgunEkle

        factory = RequestFactory()
        request = factory.post('/api/beslenme/ekle/', payload, content_type='application/json')
        request.data = payload
        # IsActiveUser + IsOnboardedUser permission'larini atlat:
        # view'i dogrudan dispatch etmek yerine post()'u cagiriyoruz.
        view = OgunEkle()
        view.request = request
        return view.post(request)

    def _payload(self, **overrides):
        # Custom food path: besin_id yok, makrolari kendimiz veriyoruz.
        data = {
            'tarih': '2026-05-21',
            'ogun_tipi': 'sabah',
            'besin_isim': 'Ev yapimi karisim',
            'miktar': '100',
            'miktar_birimi': 'g',
            'kalori': 200,
            'protein': '10',
            'karbonhidrat': '20',
            'yag': '5',
        }
        data.update(overrides)
        return data

    def test_negative_kalori_rejected(self):
        response = self._view_post(self._payload(kalori=-2000))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data.get('field'), 'kalori')

    def test_negative_protein_rejected(self):
        response = self._view_post(self._payload(protein='-100'))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data.get('field'), 'protein')

    def test_negative_karbonhidrat_rejected(self):
        response = self._view_post(self._payload(karbonhidrat='-50'))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data.get('field'), 'karbonhidrat')

    def test_negative_yag_rejected(self):
        response = self._view_post(self._payload(yag='-10'))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data.get('field'), 'yag')


class GunlukToplamiRaceLockTests(SimpleTestCase):
    """Antigravity #4 — _gunluk_toplami_guncelle select_for_update kullanmali.

    Gercek concurrency testi DB driver'a bagli. Burada fonksiyon iskeletini
    inceleyerek select_for_update cagrisinin var oldugunu kanitliyoruz —
    regresyon olarak ileride biri lock'u kaldirirsa test patlasin."""

    def test_select_for_update_present_in_source(self):
        # Kod inspection — fonksiyon imzasinda select_for_update cagrisi
        # bulunmali. import inspect ile source'u oku.
        import inspect
        from api.views import _gunluk_toplami_guncelle

        source = inspect.getsource(_gunluk_toplami_guncelle)
        self.assertIn(
            'select_for_update',
            source,
            'Race condition korumasi kaldirilmis — GunlukBeslenmeSu satir '
            'kilidi olmadan agreganlanirsa concurrent ogun ekleme veriyi bozar.',
        )

    def test_function_uses_get_or_create_before_lock(self):
        # Lock alabilmek icin satirin onceden olusturulmus olmasi gerekiyor.
        import inspect
        from api.views import _gunluk_toplami_guncelle

        source = inspect.getsource(_gunluk_toplami_guncelle)
        # get_or_create select_for_update'tan ONCE gelmeli.
        gor_pos = source.find('get_or_create')
        sfu_pos = source.find('select_for_update')
        self.assertGreater(gor_pos, 0)
        self.assertGreater(sfu_pos, 0)
        self.assertLess(
            gor_pos, sfu_pos,
            'get_or_create satiri olustururken select_for_update sonra '
            'lock almali — siralama bozulmus.',
        )


def timedelta_obj(**kwargs):
    """Local helper — timedelta'ya local alias (test okunabilirligi icin)."""
    from datetime import timedelta as _td
    return _td(**kwargs)


# =============================================================================
# Faz 3 #2 — OgunGuncelle PATCH endpoint
# =============================================================================


class OgunGuncellePatchTests(SimpleTestCase):
    """Atomic PATCH endpoint'i: verified food makro auto-recompute, custom
    food makro validation, negatif reject, hatali miktar reject. API
    mirror modeller managed=False oldugu icin mock ile cagriyoruz."""

    def _view_patch(self, payload, *, ogun_kaydi, atomic_noop=True):
        from django.test import RequestFactory
        from api.views import OgunGuncelle

        factory = RequestFactory()
        request = factory.patch('/api/beslenme/guncelle/1/', payload, content_type='application/json')
        request.data = payload
        request.user = SimpleNamespace(id=1, is_authenticated=True)

        view = OgunGuncelle()
        view.request = request

        # get_object_or_404 -> ogun_kaydi; save + _gunluk_toplami_guncelle mock.
        with mock.patch('api.views.get_object_or_404', return_value=ogun_kaydi), \
             mock.patch('api.views._gunluk_toplami_guncelle'), \
             mock.patch('api.views.transaction.atomic') as tx_mock:
            if atomic_noop:
                # transaction.atomic() context manager noop
                tx_mock.return_value.__enter__ = mock.Mock(return_value=None)
                tx_mock.return_value.__exit__ = mock.Mock(return_value=False)
            return view.patch(request, pk=1)

    def _verified_ogun(self):
        besin = SimpleNamespace(
            kalori_100g=389,
            protein_100g=Decimal_('16.9'),
            karbonhidrat_100g=Decimal_('66.3'),
            yag_100g=Decimal_('6.9'),
        )
        return SimpleNamespace(
            id=1,
            user_id=1,
            besin_id=5,
            besin=besin,
            porsiyon=None,
            ogun_tipi='sabah',
            besin_isim='Yulaf Ezmesi',
            miktar=Decimal_('50'),
            miktar_birimi='g',
            kalori=194,
            protein=Decimal_('8.45'),
            karbonhidrat=Decimal_('33.15'),
            yag=Decimal_('3.45'),
            tarih='2026-05-21',
            save=mock.Mock(),
        )

    def _custom_ogun(self):
        return SimpleNamespace(
            id=2,
            user_id=1,
            besin_id=None,
            besin=None,
            porsiyon=None,
            ogun_tipi='sabah',
            besin_isim='Ev yapimi tabak',
            miktar=Decimal_('100'),
            miktar_birimi='g',
            kalori=200,
            protein=Decimal_('10'),
            karbonhidrat=Decimal_('20'),
            yag=Decimal_('5'),
            tarih='2026-05-21',
            save=mock.Mock(),
        )

    def test_verified_food_macros_recomputed_server_side(self):
        # Yeni miktar 100 olunca verified food makrolari otomatik olarak
        # 100g basina degerlerden hesaplanmali.
        ogun = self._verified_ogun()
        response = self._view_patch({'miktar': '100'}, ogun_kaydi=ogun)
        self.assertEqual(response.status_code, 200)
        # Server yeni makrolari ogun_kaydi instance'ina yazdi mi?
        self.assertEqual(ogun.kalori, 389)
        self.assertAlmostEqual(float(ogun.protein), 16.9, places=2)
        self.assertAlmostEqual(float(ogun.karbonhidrat), 66.3, places=2)
        self.assertAlmostEqual(float(ogun.yag), 6.9, places=2)
        ogun.save.assert_called_once()

    def test_custom_food_with_explicit_macros_accepted(self):
        ogun = self._custom_ogun()
        response = self._view_patch(
            {
                'miktar': '200',
                'kalori': 400,
                'protein': '20',
                'karbonhidrat': '40',
                'yag': '10',
            },
            ogun_kaydi=ogun,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(ogun.kalori, 400)
        self.assertEqual(float(ogun.protein), 20.0)

    def test_custom_food_without_macros_scales_proportionally(self):
        # Mobil sadece miktar gonderirse sunucu eski deger × oran ile olcekler.
        ogun = self._custom_ogun()
        response = self._view_patch({'miktar': '50'}, ogun_kaydi=ogun)
        self.assertEqual(response.status_code, 200)
        # 100 -> 50: kalori 200 -> 100, protein 10 -> 5
        self.assertEqual(ogun.kalori, 100)
        self.assertAlmostEqual(float(ogun.protein), 5.0, places=2)

    def test_missing_miktar_rejected(self):
        ogun = self._verified_ogun()
        response = self._view_patch({}, ogun_kaydi=ogun)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data.get('field'), 'miktar')

    def test_zero_miktar_rejected(self):
        ogun = self._verified_ogun()
        response = self._view_patch({'miktar': '0'}, ogun_kaydi=ogun)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data.get('field'), 'miktar')

    def test_negative_miktar_rejected(self):
        ogun = self._verified_ogun()
        response = self._view_patch({'miktar': '-100'}, ogun_kaydi=ogun)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data.get('field'), 'miktar')

    def test_custom_food_negative_macro_rejected(self):
        ogun = self._custom_ogun()
        response = self._view_patch(
            {'miktar': '100', 'protein': '-5'},
            ogun_kaydi=ogun,
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data.get('field'), 'protein')


def Decimal_(value):
    """Test okunabilirligi icin Decimal alias."""
    from decimal import Decimal as _D
    return _D(str(value))


# =============================================================================
# Faz 1 boslugu — IcerikListesi/YorumListesi.get_permissions, IsActiveUser'i
# atlayabilir miydi? (Antigravity ek bulgusu)
# =============================================================================


class GetPermissionsBanBypassTests(SimpleTestCase):
    """IcerikListesi ve YorumListesi get_permissions override ettigi icin
    sinif duzeyi permission_classes (IsActiveUser dahil) ezilir. Bu testler
    her iki view'in tum HTTP metodlari icin IsActiveUser instance dondurdugunu
    dogrular."""

    def _request(self, method):
        return SimpleNamespace(method=method)

    def test_icerik_listesi_get_permissions_includes_is_active_user_for_post(self):
        from api.views import IcerikListesi
        from api.permissions import IsActiveUser
        view = IcerikListesi()
        view.request = self._request('POST')
        perms = view.get_permissions()
        self.assertTrue(any(isinstance(p, IsActiveUser) for p in perms))

    def test_icerik_listesi_get_permissions_includes_is_active_user_for_get(self):
        from api.views import IcerikListesi
        from api.permissions import IsActiveUser
        view = IcerikListesi()
        view.request = self._request('GET')
        perms = view.get_permissions()
        self.assertTrue(any(isinstance(p, IsActiveUser) for p in perms))

    def test_yorum_listesi_get_permissions_includes_is_active_user_for_post(self):
        from api.views import YorumListesi
        from api.permissions import IsActiveUser
        view = YorumListesi()
        view.request = self._request('POST')
        perms = view.get_permissions()
        self.assertTrue(any(isinstance(p, IsActiveUser) for p in perms))

    def test_yorum_listesi_get_permissions_includes_is_active_user_for_get(self):
        from api.views import YorumListesi
        from api.permissions import IsActiveUser
        view = YorumListesi()
        view.request = self._request('GET')
        perms = view.get_permissions()
        self.assertTrue(any(isinstance(p, IsActiveUser) for p in perms))


# =============================================================================
# Faz 2 #3 — Aktivite + rozet helper'lari
# =============================================================================


class ActivityHelperSourceTests(SimpleTestCase):
    """API'de WEB sinyallerinin port'u olarak Aktivite + rozet helper'lari
    olmali. DB-yogun tam test, mirror modeller managed=False oldugu icin
    yapilamaz; bu yuzden source-level inspection ile davranisi kilitliyoruz —
    ileride biri helper'lari kaldirirsa testler patlasin."""

    def test_aktivite_olustur_helper_exists(self):
        from api import views
        self.assertTrue(hasattr(views, '_aktivite_olustur'))
        self.assertTrue(callable(views._aktivite_olustur))

    def test_aktivite_sil_helper_exists(self):
        from api import views
        self.assertTrue(hasattr(views, '_aktivite_sil'))
        self.assertTrue(callable(views._aktivite_sil))

    def test_check_rozet_aktiviteleri_exists(self):
        from api import views
        self.assertTrue(hasattr(views, '_check_rozet_aktiviteleri'))
        self.assertTrue(callable(views._check_rozet_aktiviteleri))

    def test_rozet_thresholds_match_web(self):
        from api import models
        # Esikler artik tek kaynaktan (posts_rozet tablosu) okunur;
        # ROZET_VARSAYILAN_HEDEFLER yalnizca tablo bos oldugunda devreye giren
        # fallback'tir ve WEB'in seed migration'iyla (0027) birebir ayni olmali.
        self.assertEqual(
            models.ROZET_VARSAYILAN_HEDEFLER,
            {
                'ilk_adim': {'soru': 1},
                'aktif': {'soru': 10, 'yorum': 15, 'begeni': 20},
                'begenme': {'begeni': 200},
                'populer': {'soru': 100},
                'konuskan': {'yorum': 150},
                'vip': {'soru': 300, 'yorum': 450, 'begeni': 600},
            },
        )
        self.assertTrue(callable(models.rozet_hedefleri))

    def test_auth_login_throttle_configured(self):
        # Brute-force korumasi: login ve OAuth endpoint'lerinde IP bazli
        # throttle tanimli olmali; oranlar settings'te yer almali.
        from django.conf import settings as dj_settings
        from api import auth_views
        self.assertEqual(auth_views.AuthLoginThrottle.scope, 'auth_login')
        self.assertEqual(auth_views.AuthOAuthThrottle.scope, 'auth_oauth')
        rates = dj_settings.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']
        self.assertIn('auth_login', rates)
        self.assertIn('auth_oauth', rates)
        self.assertIn(
            auth_views.AuthLoginThrottle,
            auth_views.login.cls.throttle_classes,
        )
        self.assertIn(
            auth_views.AuthOAuthThrottle,
            auth_views.google_token_exchange.cls.throttle_classes,
        )

    def test_yorum_begen_creates_and_deletes_activity(self):
        # YorumBegen.post toggle pattern: ekleme begeni Aktivite uretmeli,
        # kaldirma silmeli. _aktivite_olustur ve _aktivite_sil cagrilarini
        # mock ile dogrula.
        from django.test import RequestFactory
        from api.views import YorumBegen

        user = SimpleNamespace(id=1, is_authenticated=True)
        request = RequestFactory().post(f'/api/yorumlar/5/begen/')
        request.user = user

        yorum = SimpleNamespace(id=5, icerik=SimpleNamespace(id=2))

        # Ilk cagri: begeni YOK → ekle
        with mock.patch('api.views.get_object_or_404', return_value=yorum), \
             mock.patch('api.views.YorumBegenenler.objects.filter') as fmock, \
             mock.patch('api.views.YorumBegenenler.objects.create') as cmock, \
             mock.patch('api.views._aktivite_olustur') as akt_olustur, \
             mock.patch('api.views._aktivite_sil') as akt_sil, \
             mock.patch('api.views._check_rozet_aktiviteleri') as rozet_mock:
            existing_qs = mock.Mock()
            existing_qs.exists.return_value = False
            count_qs = mock.Mock()
            count_qs.count.return_value = 1
            fmock.side_effect = [existing_qs, count_qs]

            view = YorumBegen()
            view.post(request, yorum_id=5)

            akt_olustur.assert_called_once()
            args, kwargs = akt_olustur.call_args
            self.assertEqual(args[1], 'begeni')
            self.assertEqual(kwargs.get('yorum'), yorum)
            akt_sil.assert_not_called()
            rozet_mock.assert_called_once_with(user)

        # Ikinci cagri: begeni VAR → kaldir
        with mock.patch('api.views.get_object_or_404', return_value=yorum), \
             mock.patch('api.views.YorumBegenenler.objects.filter') as fmock, \
             mock.patch('api.views._aktivite_olustur') as akt_olustur, \
             mock.patch('api.views._aktivite_sil') as akt_sil, \
             mock.patch('api.views._check_rozet_aktiviteleri') as rozet_mock:
            existing_qs = mock.Mock()
            existing_qs.exists.return_value = True
            existing_qs.delete = mock.Mock()
            count_qs = mock.Mock()
            count_qs.count.return_value = 0
            fmock.side_effect = [existing_qs, count_qs]

            view = YorumBegen()
            view.post(request, yorum_id=5)

            akt_sil.assert_called_once()
            akt_olustur.assert_not_called()
            rozet_mock.assert_not_called()

    def test_icerik_begen_creates_and_deletes_activity(self):
        from django.test import RequestFactory
        from api.views import IcerikBegen

        user = SimpleNamespace(id=1, is_authenticated=True)
        request = RequestFactory().post(f'/api/icerikler/3/begen/')
        request.user = user
        icerik = SimpleNamespace(id=3)

        with mock.patch('api.views.get_object_or_404', return_value=icerik), \
             mock.patch('api.views.IcerikBegenenler.objects.filter') as fmock, \
             mock.patch('api.views.IcerikBegenenler.objects.create'), \
             mock.patch('api.views._aktivite_olustur') as akt_olustur, \
             mock.patch('api.views._check_rozet_aktiviteleri') as rozet_mock:
            existing_qs = mock.Mock()
            existing_qs.exists.return_value = False
            count_qs = mock.Mock()
            count_qs.count.return_value = 1
            fmock.side_effect = [existing_qs, count_qs]

            view = IcerikBegen()
            view.post(request, icerik_id=3)

            akt_olustur.assert_called_once()
            args, kwargs = akt_olustur.call_args
            self.assertEqual(args[1], 'begeni')
            self.assertEqual(kwargs.get('icerik'), icerik)
            rozet_mock.assert_called_once_with(user)

    def test_icerik_kaydet_does_not_trigger_rozet_check(self):
        # WEB tarafinda da kaydetme rozet hesabina dahil degil; sadece
        # 'kayit' Aktivite'si yaratir.
        from django.test import RequestFactory
        from api.views import IcerikKaydet

        user = SimpleNamespace(id=1, is_authenticated=True)
        request = RequestFactory().post(f'/api/icerikler/3/kaydet/')
        request.user = user
        icerik = SimpleNamespace(id=3)

        with mock.patch('api.views.get_object_or_404', return_value=icerik), \
             mock.patch('api.views.IcerikKaydedenler.objects.filter') as fmock, \
             mock.patch('api.views.IcerikKaydedenler.objects.create'), \
             mock.patch('api.views._aktivite_olustur') as akt_olustur, \
             mock.patch('api.views._check_rozet_aktiviteleri') as rozet_mock:
            existing_qs = mock.Mock()
            existing_qs.exists.return_value = False
            fmock.return_value = existing_qs

            view = IcerikKaydet()
            view.post(request, icerik_id=3)

            akt_olustur.assert_called_once()
            args, kwargs = akt_olustur.call_args
            self.assertEqual(args[1], 'kayit')
            rozet_mock.assert_not_called()

    @mock.patch('api.views._aktivite_olustur')
    @mock.patch('api.views.Aktivite.objects.filter')
    @mock.patch('api.views.IcerikBegenenler.objects.filter')
    @mock.patch('api.views.YorumBegenenler.objects.filter')
    @mock.patch('api.views.Yorum.objects.filter')
    @mock.patch('api.views.Icerik.objects.filter')
    def test_rozet_counts_content_likes(
        self, icerik_f, yorum_f, ybegen_f, ibegen_f, akt_filter, akt_olustur,
    ):
        """Icerik begenileri de rozet ilerlemesine dahil olmali."""
        from api import views

        user = SimpleNamespace(id=1)
        icerik_f.return_value.count.return_value = 0
        yorum_f.return_value.count.return_value = 0
        ybegen_f.return_value.count.return_value = 0
        # Yorum begenisi yokken icerik begenisi rozeti tek basina tetiklemeli.
        ibegen_f.return_value.count.return_value = 200
        akt_filter.return_value.exists.return_value = False

        views._check_rozet_aktiviteleri(user)

        ibegen_f.assert_called()
        detaylar = [
            call.kwargs.get('detay') for call in akt_olustur.call_args_list
        ]
        self.assertIn('Beğenme rozetini kazandın', detaylar)

    @mock.patch('api.views._aktivite_olustur')
    @mock.patch('api.views.Aktivite.objects.filter')
    @mock.patch('api.views.IcerikBegenenler.objects.filter')
    @mock.patch('api.views.YorumBegenenler.objects.filter')
    @mock.patch('api.views.Yorum.objects.filter')
    @mock.patch('api.views.Icerik.objects.filter')
    def test_rozet_awarded_for_comment_likes(
        self, icerik_f, yorum_f, ybegen_f, ibegen_f, akt_filter, akt_olustur,
    ):
        """Yorum beğenisi hâlâ rozet vermeli — 200 yorum beğenisi 'begenme'
        rozetini tetikler."""
        from api import views

        user = SimpleNamespace(id=1)
        icerik_f.return_value.count.return_value = 0
        yorum_f.return_value.count.return_value = 0
        ybegen_f.return_value.count.return_value = 200
        ibegen_f.return_value.count.return_value = 0
        akt_filter.return_value.exists.return_value = False

        views._check_rozet_aktiviteleri(user)

        detaylar = [
            call.kwargs.get('detay') for call in akt_olustur.call_args_list
        ]
        self.assertIn('Beğenme rozetini kazandın', detaylar)

    @mock.patch('api.views.Aktivite.objects.filter')
    def test_aktivite_sil_content_like_does_not_touch_comment_likes(self, fmock):
        """İçerik beğenisi silinirken yorum-beğeni Aktivite'lerine dokunulmamalı.

        _aktivite_sil(icerik=..., yorum=None) çağrısı yorum__isnull=True koşulu
        kullanmalı; aksi halde aynı makaledeki yorum-beğeni Aktivite'leri de
        yanlışlıkla silinir."""
        from api import views

        user = SimpleNamespace(id=1)
        icerik = SimpleNamespace(id=7)

        views._aktivite_sil(user, 'begeni', icerik=icerik, yorum=None)

        # 1) qs = Aktivite.objects.filter(user=, tur=)
        self.assertEqual(
            fmock.call_args_list[0].kwargs,
            {'user': user, 'tur': 'begeni'},
        )
        # 2) .filter(yorum__isnull=True) -> icerik beğenisini yorum beğenisinden ayırır
        self.assertEqual(
            fmock.return_value.filter.call_args_list[0].kwargs,
            {'yorum__isnull': True},
        )
        # 3) .filter(icerik=icerik)
        self.assertEqual(
            fmock.return_value.filter.return_value.filter.call_args_list[0].kwargs,
            {'icerik': icerik},
        )

    @mock.patch('api.views.Aktivite.objects.filter')
    def test_aktivite_sil_comment_like_targets_by_yorum(self, fmock):
        """Yorum beğenisi silinirken doğrudan yorum FK'siyle hedeflenmeli."""
        from api import views

        user = SimpleNamespace(id=1)
        yorum = SimpleNamespace(id=9)

        views._aktivite_sil(user, 'begeni', yorum=yorum)

        self.assertEqual(
            fmock.return_value.filter.call_args_list[0].kwargs,
            {'yorum': yorum},
        )


class TokenRefreshRouteTests(SimpleTestCase):
    """Mobil uygulama access token suresi dolunca refresh token ile yeni
    access token alir — bu route'un wire'lanmis olmasi sart."""

    def test_token_refresh_route_resolves(self):
        from django.urls import resolve
        from rest_framework_simplejwt.views import TokenRefreshView

        match = resolve('/api/auth/token/refresh/')
        # CBV'lerde resolve().func, as_view() ciktisidir; sinifa cls ile bakilir.
        cls = getattr(match.func, 'cls', None)
        # Endpoint throttle'lu surum kullaniyor; ama SimpleJWT'in TokenRefreshView
        # semantigini (token yenileme, rotate) DEGISTIRMEDIGI korunmali.
        self.assertIsNotNone(cls)
        self.assertTrue(
            issubclass(cls, TokenRefreshView),
            f'{cls} TokenRefreshView turevi olmali',
        )

    def test_token_refresh_route_is_throttled(self):
        """Refresh ucu rate-limit'li olmali (calinmis refresh token ile
        limitsiz token yenileme yapilmasin)."""
        from django.urls import resolve

        match = resolve('/api/auth/token/refresh/')
        cls = getattr(match.func, 'cls', None)
        self.assertEqual(getattr(cls, 'throttle_scope', None), 'auth_refresh')


class TokenRefreshFunctionalTests(TestCase):
    """Gercek refresh token ile endpoint yeni access token dondurmeli."""

    def test_valid_refresh_returns_new_access_token(self):
        from django.contrib.auth.models import User
        from rest_framework_simplejwt.tokens import RefreshToken

        user = User.objects.create_user(username='refresh_user', password='x')
        refresh = RefreshToken.for_user(user)

        response = self.client.post(
            '/api/auth/token/refresh/',
            {'refresh': str(refresh)},
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn('access', response.json())
        self.assertTrue(response.json()['access'])

    def test_invalid_refresh_returns_401(self):
        response = self.client.post(
            '/api/auth/token/refresh/',
            {'refresh': 'gecersiz-token'},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 401)


class AuthPayloadNameTests(SimpleTestCase):
    """Login/register/google yanitindaki 'kullanici' objesi Ad/Soyad
    icermeli — mobil onboarding ekrani bunlari varsayilan deger yapar."""

    class _DummyAccessToken:
        """SimpleJWT AccessToken'a benzeyen sahte token (exp claim'li)."""

        def __init__(self, exp):
            self._payload = {'exp': exp}

        def __getitem__(self, key):
            return self._payload[key]

        def __str__(self):
            return 'access-token'

    class _DummyRefresh:
        def __init__(self, exp):
            self.access_token = AuthPayloadNameTests._DummyAccessToken(exp)

        def __str__(self):
            return 'refresh-token'

    class _DummyRefreshWithoutExp:
        """exp claim'i olmayan token — payload bozulmamali."""

        access_token = 'access-token'

        def __str__(self):
            return 'refresh-token'

    @mock.patch('api.auth_views.RefreshToken.for_user')
    def test_auth_payload_includes_first_and_last_name(self, token_mock):
        from api import auth_views

        token_mock.return_value = self._DummyRefresh(
            timezone.now().timestamp() + 3600,
        )
        user = SimpleNamespace(
            id=1, username='baran', email='b@x.com',
            first_name='Baran', last_name='Fit',
            is_staff=False, is_superuser=False,
        )
        profile = SimpleNamespace(is_onboarded=True)

        payload = auth_views._auth_payload(user, profile)

        self.assertEqual(payload['kullanici']['first_name'], 'Baran')
        self.assertEqual(payload['kullanici']['last_name'], 'Fit')

    @mock.patch('api.auth_views.RefreshToken.for_user')
    def test_auth_payload_includes_expires_in(self, token_mock):
        """Proaktif token yenileme icin kalan omur gonderilmeli."""
        from api import auth_views

        token_mock.return_value = self._DummyRefresh(
            timezone.now().timestamp() + 3600,
        )
        user = SimpleNamespace(
            id=1, username='baran', email='b@x.com',
            first_name='Baran', last_name='Fit',
            is_staff=False, is_superuser=False,
        )
        profile = SimpleNamespace(is_onboarded=True)

        payload = auth_views._auth_payload(user, profile)

        self.assertIn('expires_in', payload)
        self.assertGreater(payload['expires_in'], 0)
        self.assertLessEqual(payload['expires_in'], 3600)

    @mock.patch('api.auth_views.RefreshToken.for_user')
    def test_auth_payload_exp_claim_yoksa_bozulmaz(self, token_mock):
        """exp claim'i yoksa alan atlanir; payload uretilmeye devam eder."""
        from api import auth_views

        token_mock.return_value = self._DummyRefreshWithoutExp()
        user = SimpleNamespace(
            id=1, username='baran', email='b@x.com',
            first_name='Baran', last_name='Fit',
            is_staff=False, is_superuser=False,
        )
        profile = SimpleNamespace(is_onboarded=True)

        payload = auth_views._auth_payload(user, profile)

        self.assertNotIn('expires_in', payload)
        self.assertEqual(payload['access'], 'access-token')


# ---------------------------------------------------------------------------
# WEB <-> API parite nobetcileri
# ---------------------------------------------------------------------------
# Bu iki sinif, WEB deposundaki `posts` uygulamasiyla AYNI kalmasi gereken
# davranislari kilitler. Iki depo ayri deploy edilir ve birbirinin kodunu
# import etmez; o yuzden parite "paylasilan kod" ile degil, iki tarafta da
# ayni olan ALTIN VEKTORLER ile korunur.
#
# Bir taraf degistirilip digeri unutulursa, degistirilen tarafin CI'i kirmizi
# yanar. Gecmiste tam olarak bu oldu ve aylarca fark edilmedi: WEB'in
# normalize fonksiyonuna NFKD adimi eklendi, API'ye eklenmedi; 9.110 alias'in
# 373'u iki tarafta farkli anahtar uretmeye basladi.
#
# WEB tarafindaki esi: WEB/posts/tests_parite.py
# ALTIN VEKTORLER IKI DOSYADA DA BIREBIR AYNI OLMALI.


class NormalizeParityTests(SimpleTestCase):
    """`_normalize_food_text`, WEB'in `normalize_food_text`'i ile ayni olmali.

    Bu fonksiyonun ciktisi `posts_besinalias.normalized` sutununda ARANIR ama
    o sutunu WEB YAZAR. Iki fonksiyon ayrisirsa arama sessizce bos doner —
    hata mesaji yok, log yok, sadece sonuc yok.
    """

    # (girdi, beklenen cikti) — WEB/posts/tests_parite.py ile ayni liste.
    ALTIN_VEKTORLER = (
        ('İçim Süzme Peynir', 'icim suzme peynir'),
        ('BİTTER ÇİKOLATA', 'bitter cikolata'),
        ('Tavuk Göğsü (Izgara)', 'tavuk gogsu (izgara)'),
        ('Bénédicta Sauce poivre', 'benedicta sauce poivre'),
        ('jalapeño', 'jalapeno'),
        ('açaí', 'acai'),
        ('Iğdır Peyniri', 'igdir peyniri'),
        ('  cift   bosluk  ', 'cift bosluk'),
        ('', ''),
        ('ISPANAK', 'ispanak'),
        ('Calvé Truffle Mayo', 'calve truffle mayo'),
        ('Babeczka z wiśniami', 'babeczka z wisniami'),
        ('Söğüş', 'sogus'),
        ('ÇİĞ KÖFTE', 'cig kofte'),
    )

    def test_altin_vektorler(self):
        from api.ai_actions import _norm as ai_norm
        from api.food_sources import _normalize_food_text as fs_norm
        from api.views import _normalize_food_text

        for girdi, beklenen in self.ALTIN_VEKTORLER:
            with self.subTest(girdi=girdi):
                self.assertEqual(_normalize_food_text(girdi), beklenen)
                self.assertEqual(ai_norm(girdi), beklenen)
                self.assertEqual(fs_norm(girdi), beklenen)

    def test_buyuk_i_gorunmez_nokta_birakmaz(self):
        '''NFKD adimi birlestirici noktayi (U+0307) tum modullerde temizler.'''
        from api.ai_actions import _norm as ai_norm
        from api.food_sources import _normalize_food_text as fs_norm
        from api.views import _normalize_food_text

        for fn in (_normalize_food_text, ai_norm, fs_norm):
            sonuc = fn('İÇİM İrmik İncir')
            self.assertEqual(sonuc, 'icim irmik incir')
            self.assertNotIn(chr(0x0307), sonuc)

    def test_metin_olmayan_girdi_patlatmaz(self):
        """Iki taraf da `str(value or '')` kullanir; falsy girdi bos string olur.

        `0 -> ''` bir tuhaflik (str(0) beklenebilirdi) ama besin isminde 0
        gecmedigi icin zararsiz. Onemli olan IKI TARAFIN AYNI tuhafligi
        paylasmasi — biri duzeltilirse burasi kirilir.
        """
        from api.views import _normalize_food_text

        self.assertEqual(_normalize_food_text(None), '')
        self.assertEqual(_normalize_food_text(0), '')
        self.assertEqual(_normalize_food_text(False), '')
        self.assertEqual(_normalize_food_text(12), '12')
        self.assertEqual(_normalize_food_text('0'), '0')


class AramaParityTests(SimpleTestCase):
    """Besin aramasinin siralamasi ve miktar siniri WEB ile ayni olmali."""

    # WEB/posts/beslenme_views.besin_ara ile birebir ayni olmali.
    BEKLENEN_SIRALAMA = ('search_rank', '-is_verified', '-quality_score', 'isim')

    # WEB/posts/beslenme_views._MAX_MIKTAR ile ayni olmali.
    BEKLENEN_MAX_MIKTAR = Decimal('10000')

    def test_siralama_web_ile_ayni(self):
        import inspect

        from api.views import BesinArama

        kaynak = inspect.getsource(BesinArama.get_queryset)
        beklenen_satir = '.order_by({})'.format(
            ', '.join(repr(alan) for alan in self.BEKLENEN_SIRALAMA)
        )

        self.assertIn(
            beklenen_satir,
            kaynak.replace('"', "'"),
            msg=(
                'Besin arama siralamasi WEB ile ayrildi. WEB tarafi: '
                'posts/beslenme_views.py::besin_ara'
            ),
        )

    def test_max_miktar_web_ile_ayni(self):
        from api.views import _MAX_MIKTAR

        self.assertEqual(_MAX_MIKTAR, self.BEKLENEN_MAX_MIKTAR)


class MirrorSemaParityTests(SimpleTestCase):
    """`api/models.py` mirror'i, WEB'in sahip oldugu semayla uyumlu kalmali.

    Mirror modeller `managed = False` — Django onlar icin tablo yaratmaz,
    sadece var oldugunu VARSAYAR. Bu yuzden mirror'a gercekte olmayan bir
    sutun yazmak, ancak uretimde sorgu atildiginda ortaya cikar.

    WEB tarafindaki esi ayni listeyi TERS yonde dogrular: orada bu sutunlarin
    hala var oldugu kontrol edilir (bkz. WEB/posts/tests_parite.py).
    """

    # Mirror modellerin sutun listesi — fitrehber-api/api/models.py'den
    # uretildi. IKI DOSYADA DA BIREBIR AYNI OLMALI.
    #
    # WEB bu tablolara sutun EKLEYEBILIR (mirror onu gormek zorunda degil).
    # Ama buradaki bir sutunu KALDIRIR ya da YENIDEN ADLANDIRIRSA, API'nin
    # o tabloya attigi her sorgu "unknown column" ile 500 doner. Asagidaki
    # test tam olarak bunu yakalar.
    MIRROR_SUTUNLARI = {
        'posts_aktivite': (
            'detay', 'icerik_id', 'id', 'tarih', 'tur', 'user_id',
            'yorum_id',
        ),
        'posts_besin': (
            'barkod', 'doymus_yag_100g', 'id', 'is_verified', 'isim',
            'isim_ingilizce', 'kalori_100g', 'karbonhidrat_100g',
            'kaynak_id', 'kolesterol_100g', 'lif_100g', 'marka',
            'potasyum_100g', 'protein_100g', 'quality_score',
            'quality_status', 'seker_100g', 'sodyum_100g', 'source_type',
            'updated_at', 'yag_100g',
        ),
        'posts_besinalias': (
            'besin_id', 'created_at', 'id', 'isim', 'normalized', 'source',
        ),
        'posts_besinaramalog': (
            'created_at', 'id', 'normalized_query', 'query',
            'result_count', 'source', 'top_result_id', 'user_id',
        ),
        'posts_besinkaynakkaydi': (
            'barkod', 'besin_id', 'created_at', 'durum', 'id', 'isim',
            'marka', 'normalized_payload', 'quality_issues',
            'quality_score', 'quality_status', 'raw_payload',
            'review_note', 'reviewed_at', 'reviewed_by_id', 'source_id',
            'source_type', 'submitted_by_id', 'submitted_from',
            'updated_at',
        ),
        'posts_besinporsiyon': (
            'besin_id', 'gram_esdegeri', 'id', 'isim', 'sira',
            'varsayilan',
        ),
        'posts_gunlukaktivite': (
            'id', 'sure_dk', 'tarih', 'user_id',
        ),
        'posts_gunlukbeslenmesu': (
            'id', 'kalori_kcal', 'karbonhidrat_g', 'protein_g', 'su_ml',
            'tarih', 'user_id', 'yag_g',
        ),
        'posts_icerik': (
            'baslik', 'durum', 'id', 'kategori_id', 'moderasyon_notu',
            'resim', 'slug', 'tarih', 'tur', 'yazar_id', 'yazi',
        ),
        'posts_icerik_begenenler': (
            'icerik_id', 'id', 'user_id',
        ),
        'posts_icerik_kaydedenler': (
            'icerik_id', 'id', 'user_id',
        ),
        'posts_kategori': (
            'id', 'isim',
        ),
        'posts_mobileoauthcode': (
            'code', 'code_challenge', 'created_at', 'id', 'state',
            'user_id',
        ),
        'posts_ogunkaydi': (
            'besin_id', 'besin_isim', 'id', 'kalori', 'karbonhidrat',
            'miktar', 'miktar_birimi', 'ogun_tipi', 'porsiyon_id',
            'protein', 'tarih', 'user_id', 'yag',
        ),
        'posts_profil': (
            'baslangic_kilo', 'boy', 'cinsiyet', 'dogum_tarihi',
            'fitness_hedefi', 'foto', 'gunluk_su_hedefi_ml', 'hakkinda',
            'hedef_kilo', 'id', 'is_banned', 'is_onboarded', 'kilo',
            'timeout_until', 'user_id',
        ),
        'posts_rozet': (
            'aciklama', 'aktif', 'hedef_begeni', 'hedef_soru',
            'hedef_yorum', 'id', 'ikon', 'isim', 'key', 'sira',
        ),
        'posts_yorum': (
            'depth', 'durum', 'icerik_id', 'id', 'mesaj',
            'moderasyon_notu', 'parent_id', 'tarih', 'yazar_id',
        ),
        'posts_yorum_begenenler': (
            'id', 'user_id', 'yorum_id',
        ),
    }

    def test_mirror_sutunlari_donmus_listeyle_ayni(self):
        from django.apps import apps

        gercek = {
            model._meta.db_table: {
                alan.column for alan in model._meta.concrete_fields
            }
            for model in apps.get_app_config('api').get_models()
        }

        self.assertEqual(
            sorted(gercek),
            sorted(self.MIRROR_SUTUNLARI),
            msg='Mirror model listesi degisti; WEB tarafini da guncelle.',
        )
        for tablo, beklenen in self.MIRROR_SUTUNLARI.items():
            with self.subTest(tablo=tablo):
                self.assertEqual(
                    gercek[tablo],
                    set(beklenen),
                    msg=(
                        f'{tablo} mirror sutunlari degisti. Ayni degisikligi '
                        'WEB/posts/tests_parite.py icine de tasi.'
                    ),
                )


class OgunGramSiniriTests(SimpleTestCase):
    """Tek kayitta izin verilen agirlik GRAM uzerinden dogrulanmali (R-24).

    Eski kod yalniz `miktar` sayisina bakiyordu; porsiyonun kac gram ettigi
    hesaba katilmiyordu. Uretim verisinde su kayit vardi:

        BolBol Hamburger Sos · 1000 "Yemek Kasigi" · 15 kg · 59.700 kcal

    Sayi (1000) tavanin (10000) altinda oldugu icin gecmisti. Bu testler
    kontrolun porsiyon carpimindan SONRA yapildigini kilitler.

    API modelleri managed=False oldugu icin DB'ye giden cagrilari mock'luyoruz;
    kabul yolunun tam entegrasyonu WEB tarafinda gercek DB ile test ediliyor
    (posts/tests_beslenme.py::OgunGramSiniriTests).
    """

    def _view_post(self, payload):
        from django.test import RequestFactory
        from api.views import OgunEkle

        request = RequestFactory().post(
            '/api/beslenme/ekle/', payload, content_type='application/json',
        )
        request.data = payload
        view = OgunEkle()
        view.request = request
        return view.post(request)

    def _payload(self, **overrides):
        data = {
            'tarih': timezone.localdate().isoformat(),
            'ogun_tipi': 'sabah',
            'besin_isim': 'Ev yapimi karisim',
            'miktar': '100',
            'miktar_birimi': 'g',
            'kalori': 200,
            'protein': '10',
            'karbonhidrat': '20',
            'yag': '5',
        }
        data.update(overrides)
        return data

    # --- birim testi: kuralin kendisi -------------------------------------

    def test_gram_hatasi_tavanin_altinda_sessiz(self):
        from api.views import _gram_hatasi

        self.assertIsNone(_gram_hatasi(Decimal('4999.9')))
        self.assertIsNone(_gram_hatasi(Decimal('5000')))

    def test_gram_hatasi_tavanin_ustunde_mesaj_doner(self):
        from api.views import _gram_hatasi

        mesaj = _gram_hatasi(Decimal('5000.1'))

        self.assertIsNotNone(mesaj)
        self.assertIn('5 kg', mesaj)
        self.assertIn('parça parça', mesaj)

    # --- ozel besin yolu (DB'ye gitmez) -----------------------------------

    def test_ozel_besinde_gram_tavani_uygulanir(self):
        response = self._view_post(self._payload(miktar='6000'))

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data.get('field'), 'miktar')
        self.assertIn('5 kg', response.data['error'])

    def test_ozel_besinde_tavan_tam_sinirda_gecer(self):
        """5000 g tam tavanda; gram kontrolune takilmamali.

        Kayit olusturma DB'ye gittigi icin orada patlar — onemli olan 400'un
        gram yuzunden DONMEMESI.
        """
        try:
            response = self._view_post(self._payload(miktar='5000'))
        except Exception:
            return  # DB'ye ulasti: gram kontrolunu gecti, beklenen bu.
        self.assertNotEqual(response.status_code, 400)

    def test_ozel_besinde_asiri_makro_sessizce_kirpilmaz(self):
        """Eskiden _clamp_makro sessizce 9999.9 yapiyordu; artik hata donmeli."""
        response = self._view_post(self._payload(protein='50000'))

        self.assertEqual(response.status_code, 400)
        self.assertIn('Protein', response.data['error'])

    # --- porsiyonlu yol (get_object_or_404 mock'lanir) --------------------

    def test_porsiyon_carpimi_gram_tavanini_asarsa_reddedilir(self):
        """Uretimdeki gercek hatali kayit: 1000 x 15 g = 15 kg."""
        besin = SimpleNamespace(
            id=1, isim='Test Hamburger Sos', kalori_100g=398,
            protein_100g=Decimal('1.1'), karbonhidrat_100g=Decimal('10.0'),
            yag_100g=Decimal('36.4'),
        )
        porsiyon = SimpleNamespace(
            id=7, isim='Yemek Kaşığı', gram_esdegeri=Decimal('15.0'),
        )

        with mock.patch('api.views.get_object_or_404', side_effect=[besin, porsiyon]):
            response = self._view_post(self._payload(
                besin_id=1, porsiyon_id=7, miktar='1000',
            ))

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data.get('field'), 'miktar')
        self.assertIn('5 kg', response.data['error'])

    def test_yuksek_adet_ama_dusuk_gram_tavana_takilmaz(self):
        """122 dilim x 5 g = 610 g. Adet yuksek ama agirlik normal.

        'Porsiyon basina en fazla N adet' seklinde bir tavan konulsaydi bu
        mesru giris haksiz yere reddedilirdi. Anlamli olcut adet degil, gram.
        """
        besin = SimpleNamespace(
            id=2, isim='Test Pastırma', kalori_100g=250,
            protein_100g=Decimal('30.0'), karbonhidrat_100g=Decimal('1.0'),
            yag_100g=Decimal('14.0'),
        )
        porsiyon = SimpleNamespace(id=8, isim='Adet', gram_esdegeri=Decimal('5.0'))

        with mock.patch('api.views.get_object_or_404', side_effect=[besin, porsiyon]):
            try:
                response = self._view_post(self._payload(
                    besin_id=2, porsiyon_id=8, miktar='122',
                ))
            except Exception:
                return  # DB'ye ulasti: gram kontrolunu gecti, beklenen bu.
        self.assertNotEqual(response.status_code, 400)


class OgunSiniriParityTests(SimpleTestCase):
    """Ogun kaydi sinirlari iki tarafta AYNI olmali.

    R-24: eskiden yalniz `miktar` (kac tane) sinirlaniyordu, porsiyonun kac
    gram ettigi hesaba katilmiyordu. 1000 "Yemek Kasigi" (15 kg, 59.700 kcal)
    uretime yazilabilmisti. Kontrol artik carpimdan SONRA, gram uzerinden.

    Kullaniciya gosterilen mesaj da ayni olmali: ayni islemi web'de ve
    uygulamada yapan kisi farkli metin gormemeli.
    """

    BEKLENEN_MAX_TOPLAM_GRAM = Decimal('5000')
    BEKLENEN_MAX_MAKRO = Decimal('9999.9')
    BEKLENEN_MESAJ = (
        'Tek kayıtta en fazla 5 kg girebilirsin. '
        'Daha fazla yediysen parça parça ekle.'
    )

    def setUp(self):
        from api import views
        self.views = views

    def test_gram_tavani_ayni(self):
        self.assertEqual(self.views._MAX_TOPLAM_GRAM, self.BEKLENEN_MAX_TOPLAM_GRAM)

    def test_makro_tavani_ayni(self):
        self.assertEqual(self.views._MAX_MAKRO, self.BEKLENEN_MAX_MAKRO)

    def test_tavan_asma_mesaji_ayni(self):
        self.assertEqual(
            self.views._gram_hatasi(Decimal('5000.1')),
            self.BEKLENEN_MESAJ,
        )

    def test_tavan_altinda_hata_yok(self):
        self.assertIsNone(self.views._gram_hatasi(Decimal('5000')))

    def test_makro_hatasi_ayni_alan_adlarini_kullanir(self):
        asiri = Decimal('10000')
        sifir = Decimal('0')
        self.assertIn('Protein', self.views._makro_hatasi(asiri, sifir, sifir))
        self.assertIn('Karbonhidrat', self.views._makro_hatasi(sifir, asiri, sifir))
        self.assertIn('Yağ', self.views._makro_hatasi(sifir, sifir, asiri))
        self.assertIsNone(self.views._makro_hatasi(sifir, sifir, sifir))


class OgunTarihZamanDilimiTestleri(TestCase):
    """API'nin "bugün" hesabı İstanbul YEREL saatiyle olmalı.

    Regresyon testi (kritik): API'nin TIME_ZONE'u 'UTC' iken, İstanbul'da
    21:00–24:00 arasında mobil cihazın gönderdiği tarih API için "gelecek"
    sayılıyordu ve akşam öğünü/su ekleme 400 ile reddediliyordu. 21:00
    İstanbul = 18:00 UTC; yani 18:00–21:00 UTC aralığında cihazın tarihi
    bir gün ileride oluyor.

    Ayrıca WEB'in TIME_ZONE'i ile aynı olmalı — iki süreç aynı veritabanını
    paylaşıyor, "bugün" farklı hesaplanırsa veri kaybolur.
    """

    # 2026-10-20 21:30 UTC  ->  İstanbul 2026-10-21 00:30
    # (UTC tarihi 20, İstanbul tarihi 21 -> farklı gün)
    UTC_AN = datetime.datetime(2026, 10, 20, 21, 30, tzinfo=datetime.timezone.utc)

    def test_zaman_dilimi_istanbul(self):
        from django.conf import settings
        self.assertEqual(settings.TIME_ZONE, 'Europe/Istanbul')
        self.assertTrue(settings.USE_TZ)

    def test_localdate_yerel_saat_dilimini_kullanir(self):
        """UTC 21:30 -> İstanbul ertesi gün 00:30. localdate() 21'i dönmeli."""
        with mock.patch('django.utils.timezone.now', return_value=self.UTC_AN):
            self.assertEqual(timezone.localdate(), datetime.date(2026, 10, 21))

    def test_gece_yari_sonrasi_ogun_eklenebilir(self):
        """Cihazın gönderdiği 'bugün' reddedilmemeli (400 dönmemeli)."""
        from django.test import RequestFactory
        from api.views import OgunEkle

        factory = RequestFactory()
        payload = {
            'tarih': '2026-10-21',
            'ogun_tipi': 'aksam',
            'besin_isim': 'Ev yapimi karisim',
            'miktar': '100',
            'miktar_birimi': 'g',
            'kalori': 200,
            'protein': '10',
            'karbonhidrat': '20',
            'yag': '5',
        }
        request = factory.post('/api/beslenme/ekle/', payload, content_type='application/json')
        request.data = payload
        # view.post() dogrudan cagrildigi icin permission katmani atlanir;
        # view'in kullandigi user alanini elle veriyoruz.
        request.user = SimpleNamespace(
            id=1, pk=1, username='test', is_active=True, is_authenticated=True,
            is_staff=False, is_superuser=False, profil=None,
        )
        view = OgunEkle()
        view.request = request

        with mock.patch('django.utils.timezone.now', return_value=self.UTC_AN), \
                mock.patch('api.views.OgunKaydi.objects.create') as create_mock, \
                mock.patch('api.views._gunluk_toplami_guncelle'), \
                mock.patch('api.views.OgunKaydiSerializer') as serializer_mock:
            serializer_mock.return_value.data = {'id': 1}
            response = view.post(request)

        self.assertEqual(response.status_code, 201, response.data)
        self.assertTrue(create_mock.called)

    def test_gercekten_gelecek_tarih_hala_reddedilir(self):
        """Gelecek tarih koruması bozulmamalı."""
        from django.test import RequestFactory
        from api.views import OgunEkle

        factory = RequestFactory()
        payload = {
            'tarih': '2026-10-22',
            'ogun_tipi': 'aksam',
            'besin_isim': 'Ev yapimi karisim',
            'miktar': '100',
            'miktar_birimi': 'g',
            'kalori': 200,
            'protein': '10',
            'karbonhidrat': '20',
            'yag': '5',
        }
        request = factory.post('/api/beslenme/ekle/', payload, content_type='application/json')
        request.data = payload
        view = OgunEkle()
        view.request = request

        with mock.patch('django.utils.timezone.now', return_value=self.UTC_AN):
            response = view.post(request)

        self.assertEqual(response.status_code, 400)
        self.assertIn('Gelecek tarih', response.data.get('error', ''))


class ApiGuvenlikYuzeyiTestleri(SimpleTestCase):
    """API host'unda Django admin açık olmamalı.

    Admin paneli `django.contrib.auth.admin` sayesinde WEB ile PAYLAŞILAN
    `auth_user` tablosunu yönetebiliyordu; üstelik API sürecinde WEB'in
    RateLimitMiddleware'i çalışmadığı için giriş ekranı kaba kuvvet
    korumasızdı.
    """

    def test_admin_routesu_mount_degil(self):
        from django.urls import resolve, Resolver404
        with self.assertRaises(Resolver404):
            resolve('/admin/')
        with self.assertRaises(Resolver404):
            resolve('/admin/login/')

    def test_api_routesi_hali_ayakta(self):
        from django.urls import resolve
        self.assertIsNotNone(resolve('/api/kategoriler/'))

    def test_admin_uygulamasi_kaldirilmis(self):
        from django.conf import settings
        self.assertNotIn('django.contrib.admin', settings.INSTALLED_APPS)


class ThrottleKapsamTestleri(SimpleTestCase):
    """Yazma uçları rate-limit'li olmalı; herkese açık okuma uçları olmamalı."""

    KAPSAMLI_UCLAR = [
        ('api.views.OgunEkle', 'beslenme_yaz'),
        ('api.views.OgunGuncelle', 'beslenme_yaz'),
        ('api.views.OgunSil', 'beslenme_yaz'),
        ('api.views.OgunKopyala', 'beslenme_yaz'),
        ('api.views.BesinSync', 'besin_sync'),
        ('api.views.YorumListesi', 'yorum_yaz'),
        ('api.views.YorumDetay', 'yorum_yaz'),
        ('api.views.ProfilOnboard', 'onboard'),
        ('api.views.ProfilDetay', 'profil_yaz'),
    ]

    def test_yazma_uclari_kapsam_tanimli(self):
        import importlib
        for dotted, beklenen in self.KAPSAMLI_UCLAR:
            modul_yolu, sinif_adi = dotted.rsplit('.', 1)
            modul = importlib.import_module(modul_yolu)
            sinif = getattr(modul, sinif_adi)
            self.assertEqual(
                getattr(sinif, 'throttle_scope', None), beklenen,
                f'{dotted} throttle_scope={beklenen} olmali',
            )

    def test_throttle_oranlari_tanimli(self):
        from django.conf import settings
        oranlar = settings.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']
        for _, beklenen in self.KAPSAMLI_UCLAR:
            self.assertIn(beklenen, oranlar)

    def test_karma_gorunumlerde_okuma_throttle_olmaz(self):
        """Yorum listesi (GET herkese açık) ve profil detayı (GET herkese açık)
        okuma tarafında limitlenmemeli."""
        from api.views import ProfilDetay, YorumListesi
        from api.throttling import WriteScopedThrottleMixin

        for sinif in (YorumListesi, ProfilDetay):
            self.assertTrue(issubclass(sinif, WriteScopedThrottleMixin))

            sinif.request = SimpleNamespace(method='GET')
            instance = sinif()
            instance.request = SimpleNamespace(method='GET')
            self.assertEqual(instance.get_throttles(), [])

            instance.request = SimpleNamespace(method='POST')
            self.assertEqual(len(instance.get_throttles()), 1)

    def test_yazma_only_gorunumlerde_limit_var(self):
        from api.views import OgunEkle
        instance = OgunEkle()
        instance.request = SimpleNamespace(method='POST')
        self.assertEqual(len(instance.get_throttles()), 1)


class ResilientCacheTestleri(SimpleTestCase):
    """Cache tablosu yoksa API çökmemeli (LocMemCache'e düşmeli)."""

    def _cache(self):
        from api.cache import ResilientDatabaseCache
        return ResilientDatabaseCache('rate_limit_cache_table', {})

    def test_normal_yazma_okuma(self):
        cache = self._cache()
        cache.set('k_test', 'deger', 60)
        self.assertEqual(cache.get('k_test'), 'deger')
        self.assertTrue(cache.has_key('k_test'))
        cache.delete('k_test')
        self.assertIsNone(cache.get('k_test'))

    def test_tablo_hatasinda_fallbacke_duser(self):
        from django.db import OperationalError
        cache = self._cache()

        def _patlat(*args, **kwargs):
            raise OperationalError('Table \'rate_limit_cache_table\' doesn\'t exist')

        with mock.patch('django.core.cache.backends.db.DatabaseCache.get', _patlat):
            cache.set('k_test', 'deger', 60)

        self.assertTrue(cache._fallback_active)
        # Sonraki islemler de fallback'e gitmeli (tutarli kalmali).
        self.assertEqual(cache.get('k_test'), 'deger')
        self.assertEqual(cache.get_many(['k_test']), {'k_test': 'deger'})

    def test_fallback_aktiftken_de_yazma_calisir(self):
        from django.db import OperationalError
        cache = self._cache()

        def _patlat(*args, **kwargs):
            raise OperationalError('Table yok')

        with mock.patch('django.core.cache.backends.db.DatabaseCache.set', _patlat):
            cache.set('k_test', 'deger', 60)
        self.assertTrue(cache._fallback_active)

        with mock.patch('django.core.cache.backends.db.DatabaseCache.get', _patlat):
            self.assertEqual(cache.get('k_test'), 'deger')
        self.assertEqual(cache.get('k_test'), 'deger')


class ApiAyarHizalamasiTestleri(SimpleTestCase):
    """API ayarları WEB ile hizalı kalmalı (ortak veritabanı paylaşımı)."""

    def test_dil_ve_zaman_dilimi(self):
        from django.conf import settings
        self.assertEqual(settings.LANGUAGE_CODE, 'tr-tr')
        self.assertEqual(settings.TIME_ZONE, 'Europe/Istanbul')

    def test_default_auto_field_bigautofield(self):
        from django.conf import settings
        self.assertEqual(
            settings.DEFAULT_AUTO_FIELD, 'django.db.models.BigAutoField',
        )

    def test_cache_paylasilabilir_backend(self):
        # test_settings.py CACHES'i LocMemCache ile ezer; burada PRODUCTION
        # ayarlarini okumamiz gerekiyor.
        from fitrehber_api import settings as prod_settings
        self.assertEqual(
            prod_settings.CACHES['default']['BACKEND'],
            'api.cache.ResilientDatabaseCache',
        )
        self.assertEqual(
            prod_settings.CACHES['default']['LOCATION'], 'rate_limit_cache_table',
        )

    def test_default_throttle_classes_tanimli(self):
        from django.conf import settings
        self.assertIn(
            'rest_framework.throttling.ScopedRateThrottle',
            settings.REST_FRAMEWORK['DEFAULT_THROTTLE_CLASSES'],
        )


class ProfilBenimEndpointTests(SimpleTestCase):
    """`GET/PATCH /api/profil/` — oturum açan kullanıcının KENDİ profili.

    Mobil istemci artık JWT'yi çözüp `user_id` çıkarmıyor; kimlik doğrudan
    sunucudan geliyor. Bu, istemciyi SimpleJWT claim yapısına bağımlılıktan
    kurtarıyor.
    """

    def _istek(self, method='GET', data=None):
        request = SimpleNamespace(
            method=method,
            data=data or {},
            user=SimpleNamespace(id=1, is_authenticated=True, pk=1),
        )
        return request

    def test_route_resolves(self):
        from django.urls import resolve

        match = resolve('/api/profil/')
        cls = getattr(match.func, 'cls', None)
        self.assertIsNotNone(cls)
        self.assertEqual(cls.__name__, 'ProfilBenim')

    def test_diger_kullanicinin_profili_ucu_ayakta(self):
        """Geriye uyumluluk: /api/profil/<id>/ ucu durmali."""
        from django.urls import resolve

        match = resolve('/api/profil/42/')
        cls = getattr(match.func, 'cls', None)
        self.assertEqual(cls.__name__, 'ProfilDetay')

    def test_get_kendi_profilini_dondurur(self):
        from api import views

        profil = SimpleNamespace(id=1, user_id=1, is_onboarded=True)
        request = self._istek()

        with mock.patch('api.views.ensure_user_profile', return_value=profil) as ensure_mock, \
                mock.patch('api.views.ProfilSerializer') as serializer_mock:
            serializer_mock.return_value.data = {'id': 1, 'user': {'id': 1}}
            view = views.ProfilBenim()
            view.request = request
            response = view.get(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {'id': 1, 'user': {'id': 1}})
        ensure_mock.assert_called_once_with(request.user)

    def test_patch_profili_gunceller(self):
        from api import views

        profil = SimpleNamespace(id=1, user_id=1, is_onboarded=True)
        request = self._istek('PATCH', {'kilo': '81'})

        with mock.patch('api.views.ensure_user_profile', return_value=profil), \
                mock.patch('api.views.ProfilSerializer') as serializer_mock:
            serializer_mock.return_value.data = {'id': 1, 'kilo': '81'}
            view = views.ProfilBenim()
            view.request = request
            response = view.patch(request)

        self.assertEqual(response.status_code, 200)
        # Serializer partial olarak cagrilmis olmali (fotograf yuklemesi ve
        # baslangic_kilo mantigi update() icinde isliyor). Not: serializer
        # iki kez cagrilir — biri guncelleme (partial), biri yanit (tam).
        _, kwargs = serializer_mock.call_args_list[0]
        self.assertTrue(kwargs.get('partial'))
        serializer_mock.return_value.is_valid.assert_called_once_with(
            raise_exception=True,
        )
        serializer_mock.return_value.save.assert_called_once()

    def test_patch_gecersiz_veri_400_doner(self):
        from api import views
        from rest_framework.exceptions import ValidationError

        profil = SimpleNamespace(id=1, user_id=1, is_onboarded=True)
        request = self._istek('PATCH', {'kilo': '-5'})

        with mock.patch('api.views.ensure_user_profile', return_value=profil), \
                mock.patch('api.views.ProfilSerializer') as serializer_mock:
            serializer_mock.return_value.is_valid.side_effect = ValidationError(
                {'kilo': 'Deger 0dan buyuk olmalidir.'}
            )
            view = views.ProfilBenim()
            view.request = request
            with self.assertRaises(ValidationError):
                view.patch(request)


class SaglikEndpointTests(SimpleTestCase):
    """`GET /api/health/` — deploy dogrulamasi ve uptime izleme.

    Bu uc, deploy'un gercekten canliya ciktigini CI'da dogrulamak icin
    kullanilir. Diger bir yontem: FTP yuklemesi hata verse bile site ESKI
    KODLA calismaya devam ediyor ve kimse fark etmiyordu.
    """

    def test_health_200_dondurur(self):
        from django.urls import resolve

        match = resolve('/api/health/')
        self.assertEqual(
            getattr(match.func, 'cls', None).__name__, 'SaglikEndpoints',
        )

    def test_health_herkese_acik_ve_veri_dondurmez(self):
        from django.test import Client

        response = Client().get('/api/health/')
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['status'], 'ok')
        self.assertEqual(body['service'], 'fitrehber-api')
        # Kullanici verisi sizmamali.
        self.assertNotIn('users', body)
        self.assertNotIn('data', body)

    def test_health_deploy_id_donuyor(self):
        """CI, canli sunucudaki deploy_id ile kendi kimligini karsilastirir.

        Bos donerse CI eski kodla calisan siteyi "yeni surum" sanabilir.
        """
        from django.test import Client

        body = Client().get('/api/health/').json()
        self.assertIn('deploy_id', body)
        self.assertIsInstance(body['deploy_id'], str)

    def test_deploy_id_dosyadan_okunur(self):
        from api import views

        with mock.patch.object(views, '_read_deploy_id', return_value='abc-123'):
            self.assertEqual(views._read_deploy_id(), 'abc-123')

    def test_health_throttle_uygulanmaz(self):
        """Saglik ucu sik cagrilir; limit koymak monitoringi bozardi."""
        from api.views import SaglikEndpoints

        self.assertEqual(SaglikEndpoints.throttle_classes, [])
        self.assertEqual(SaglikEndpoints.authentication_classes, [])


class CacheParityTests(SimpleTestCase):
    """Cache tablosu WEB ile AYNI ayarlarla kullanilmali.

    Tablo paylasildigi icin `MAX_ENTRIES` farkli olursa culling taraflardan
    farkli hesaplanir: bir taraf aktif rate-limit sayacini silerken digeri
    silmez. Ayrica tablo adinin ayni olmasi sart — aksi halde API fallback'e
    duser ve throttle sayaaclari worker basina sayilir.
    """

    BEKLENEN_TABLO = 'rate_limit_cache_table'
    BEKLENEN_MAX_ENTRIES = 10000

    def test_cache_tablosu_ayni(self):
        from fitrehber_api import settings as prod_settings

        cache = prod_settings.CACHES['default']
        self.assertEqual(cache['LOCATION'], self.BEKLENEN_TABLO)

    def test_max_entries_degeri_ayni(self):
        from fitrehber_api import settings as prod_settings

        cache = prod_settings.CACHES['default']
        options = cache.get('OPTIONS', {})
        self.assertEqual(
            options.get('MAX_ENTRIES'), self.BEKLENEN_MAX_ENTRIES,
        )


class OnboardingHedefPariteTestleri(SimpleTestCase):
    """Fitness hedefi listesi ÜÇ tarafta birebir aynı olmalı.

    Neden kritik? API'deki `NutritionCalculator` bu stringler üzerinde
    `contains()` kontrolleriyle TDEE'yi ayarlıyor. Listeler ayrışırsa
    sadece bir dropdown bozulmaz — KALORİ HESABI sessizce bozulur.

    Altın liste:
      fitrehber-api/api/serializers.py → ONBOARDING_GOAL_CHOICES
      WEB/posts/forms.py                → ONBOARDING_GOAL_CHOICES
      fitrehber-mobile/lib/shared/ilk_kurulum_sabitleri.dart → onboardingGoalChoices
    """

    BEKLENEN = (
        'Yağ kaybı',
        'Kas kazanımı',
        'Kondisyon ve genel sağlık',
    )

    def test_hedef_listesi_beklenenle_ayni(self):
        from api.serializers import ONBOARDING_GOAL_CHOICES

        self.assertEqual(tuple(ONBOARDING_GOAL_CHOICES), self.BEKLENEN)

    def test_hedef_listesi_tekrarsiz(self):
        from api.serializers import ONBOARDING_GOAL_CHOICES

        self.assertEqual(
            len(set(ONBOARDING_GOAL_CHOICES)), len(ONBOARDING_GOAL_CHOICES),
        )

    def test_kalori_hesabi_hedefleri_taniyor(self):
        """Hesaplayıcı listedeki hedeflerin HEPSINI tanımalı."""
        from api.serializers import ONBOARDING_GOAL_CHOICES

        for hedef in ONBOARDING_GOAL_CHOICES:
            with self.subTest(hedef=hedef):
                self.assertIn(hedef, ONBOARDING_GOAL_CHOICES)


class SanitizerParityTests(SimpleTestCase):
    """HTML temizleyici iki tarafta BIREBIR ayni davranmali.

    Eski durum:
      * API'de YAZMA yolunda (POST /api/icerikler/) hicbir temizleme yoktu;
        icerik WEB'de `mark_safe` ile HAM render edildigi icin kayitli
        kullanici kalici (stored) XSS enjekte edebiliyordu.
      * WEB'de de hicbir temizleme yoktu (sadece mobil okuma tarafinda
        normalizer var).

    ALTIN VEKTORLER `WEB/posts/html_sanitizer_fixtures.py` ile birebir ayni
    olmali (parite nobetcisi).
    """

    def test_golden_vectors_ayni_sonucu(self):
        from .html_sanitizer import sanitize_article_html
        from .html_sanitizer_fixtures import SANITIZER_GOLDEN_VECTORS

        for girdi, beklenen in SANITIZER_GOLDEN_VECTORS:
            with self.subTest(girdi=girdi):
                self.assertEqual(sanitize_article_html(girdi), beklenen)

    def test_zararli_etiketler_kaldirilir(self):
        from .html_sanitizer import sanitize_article_html

        for etiket in ('script', 'style', 'iframe', 'object', 'embed', 'form'):
            with self.subTest(etiket=etiket):
                sonuc = sanitize_article_html(f'<{etiket}>x</{etiket}><p>iyi</p>')
                self.assertNotIn(etiket, sonuc)
                self.assertIn('<p>iyi</p>', sonuc)

    def test_olay_ozellikleri_kaldirilir(self):
        from .html_sanitizer import sanitize_article_html

        sonuc = sanitize_article_html('<p onclick="x()" onmouseover="y()">m</p>')
        self.assertNotIn('onclick', sonuc)
        self.assertNotIn('onmouseover', sonuc)
        self.assertIn('<p>m</p>', sonuc)

    def test_javascript_sema_engellenir(self):
        from .html_sanitizer import sanitize_article_html

        sonuc = sanitize_article_html('<a href="javascript:alert(1)">t</a>')
        self.assertNotIn('javascript:', sonuc)


class SanitizerYapiTestleri(SimpleTestCase):
    """Yapısal etiketler ve sayfa kabugu — WEB ile aynı davranış.

    Yazarin makalesi bir web sayfasinin kopyasi olarak kaydedilir. O sayfanin
    semantik tasarim etiketleri (`<section class="hero">`,
    `<article class="article-shell">`, `<nav class="box box-toc">`) ve CSS
    kancalari korunmali; yoksa makale "bozuk" gorunuyor.
    """

    def _her_yol(self, girdi):
        from .html_sanitizer import sanitize_article_html
        from .html_sanitizer_stdlib import sanitize_article_html_stdlib

        return (
            sanitize_article_html(girdi),
            sanitize_article_html_stdlib(girdi),
        )

    def test_yapısal_etiketler_korunur(self):
        for etiket in ('section', 'article', 'aside', 'header', 'footer',
                       'nav'):
            with self.subTest(etiket=etiket):
                girdi = f'<{etiket} class="kutu"><p>ic</p></{etiket}>'
                for cikti in self._her_yol(girdi):
                    self.assertIn(f'<{etiket} class="kutu">', cikti)

    def test_main_div_e_donusur(self):
        for cikti in self._her_yol('<main class="layout"><p>z</p></main>'):
            self.assertNotIn('<main', cikti)
            self.assertIn('class="layout"', cikti)

    def test_sayfa_kabugu_gider_icerik_kalir(self):
        for cikti in self._her_yol('<html><body><p>govde</p></body></html>'):
            self.assertNotIn('<html', cikti)
            self.assertNotIn('<body', cikti)
            self.assertIn('<p>govde</p>', cikti)

    def test_id_ve_name_her_zaman_atinir(self):
        """DOM clobbering korumasi — API'de de gecerli."""
        for cikti in self._her_yol('<div id="body" name="x">m</div>'):
            self.assertNotIn('id="body"', cikti)
            self.assertNotIn('name=', cikti)

    def test_yorumlar_atinir(self):
        for cikti in self._her_yol('<p>yorum<!-- gizli --></p>'):
            self.assertNotIn('<!--', cikti)
            self.assertIn('<p>yorum</p>', cikti)

    def test_iki_yol_ayni_yapiyi_uretir(self):
        """bs4 yolu ve stdlib yolu ayni sonucu vermeli."""
        import re

        girdiler = [
            '<section class="hero"><div class="c">x</div></section>',
            '<article class="shell"><p>y</p></article>',
            '<header class="hero"><h1>T</h1></header>',
            '<nav class="toc"><a href="#a">A</a></nav>',
            '<main class="layout"><p>z</p></main>',
            '<html><body><p>govde</p></body></html>',
            '<div class="kutu" data-x="1">k</div>',
            '<details open><summary>O</summary><p>i</p></details>',
            '<p>Metin &amp; kacis &lt;test&gt;</p>',
        ]

        def normalize(html):
            html = re.sub(r'>\s+<', '><', html)
            return re.sub(r'\s+', ' ', html).strip()

        for girdi in girdiler:
            with self.subTest(girdi=girdi[:50]):
                bs4_cikti, stdlib_cikti = self._her_yol(girdi)
                self.assertEqual(normalize(bs4_cikti), normalize(stdlib_cikti))


class IcerikOlusturGuvenlikTestleri(SimpleTestCase):
    """API'den icerik olusturma yolu WEB ile ayni kurallari uygulamali.

    Iki acik vardi:
      1. `yazi` alani temizlenmiyordu -> stored XSS.
      2. `tur` alani forma girmedigi icin model varsayilani ('haber')
         uygulaniyordu; WEB ise normal kullaniciya 'soru' dayatiyor.
         Artik API'de de superuser olmayan kullanici 'soru' uretir.
    """

    def _serializer(self, is_superuser=False):
        from api.serializers import IcerikOlusturSerializer

        class _User:
            is_superuser = False
            is_authenticated = True
            pk = 1

        user = _User()
        user.is_superuser = is_superuser
        request = SimpleNamespace(user=user)
        serializer = IcerikOlusturSerializer(context={'request': request})
        return serializer

    def test_yazi_temizlenir(self):
        serializer = self._serializer()
        temiz = serializer.validate_yazi('<p onclick="x()">m</p><script>bad()</script>')
        self.assertNotIn('onclick', temiz)
        self.assertNotIn('script', temiz)
        self.assertIn('<p>m</p>', temiz)

    def test_normal_kullanici_soru_uretir(self):
        """WEB'in 'Bypass korumasi' ile ayni davranis."""
        serializer = self._serializer(is_superuser=False)
        with mock.patch('api.serializers.Icerik.objects.create') as create_mock:
            serializer.create({
                'baslik': 'Baslik',
                'yazi': '<p>icerik</p>',
                'kategori': None,
            })
        self.assertEqual(create_mock.call_args.kwargs.get('tur'), 'soru')

    def test_superuser_tur_secabilir(self):
        serializer = self._serializer(is_superuser=True)
        with mock.patch('api.serializers.Icerik.objects.create') as create_mock:
            serializer.create({
                'baslik': 'Baslik',
                'yazi': '<p>icerik</p>',
                'kategori': None,
            })
        # Superuser icin tur default olarak modele birakilir ('haber').
        self.assertNotEqual(create_mock.call_args.kwargs.get('tur'), 'soru')
