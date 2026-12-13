"""Guvenlik ve davranis sertlestirmeleri: XSS, GET silme, timeout, e-posta, onboarding."""
from datetime import timedelta
from unittest.mock import patch

from allauth.account.models import EmailAddress, EmailConfirmationHMAC
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.signup_limits import SIGNUP_RATE_LIMIT_MAX, increment_signup_count, is_signup_limited
from posts.forms import KullaniciKayitFormu, normalize_email
from posts.models import (
    Icerik,
    Kategori,
    YAYIN_DURUMU_GIZLI,
    Yorum,
)


def _onboard(user):
    profil = user.profil
    profil.is_onboarded = True
    profil.save(update_fields=['is_onboarded'])
    return user


@override_settings(
    RATELIMIT_LOGIN_MAX=10_000,
    RATELIMIT_GLOBAL_ANONYMOUS=10_000,
    RATELIMIT_GLOBAL_AUTHENTICATED=10_000,
    RATELIMIT_REACTION_MAX=10_000,
    RATELIMIT_COMMENT_MAX=10_000,
)
class HardeningTests(TestCase):
    def setUp(self):
        cache.clear()
        self.author = _onboard(User.objects.create_user(
            'yazar', 'yazar@example.com', 'GucluParola123!',
        ))
        self.other = _onboard(User.objects.create_user(
            'okur', 'okur@example.com', 'GucluParola123!',
        ))
        self.kategori = Kategori.objects.create(isim='Test')
        self.soru = Icerik.objects.create(
            baslik='Forum XSS',
            yazi='<script>alert(1)</script>',
            yazar=self.author,
            kategori=self.kategori,
            tur='soru',
        )
        self.haber = Icerik.objects.create(
            baslik='Makale',
            yazi='<p>Guvenli makale</p>',
            yazar=self.author,
            kategori=self.kategori,
            tur='haber',
        )

    def test_forum_body_escapes_html(self):
        response = self.client.get(self.soru.get_absolute_url())
        content = response.content.decode('utf-8')
        # Script etiketi sayfada HIC bulunmamali — ne calistirilabilir halde
        # ne de kacirilmis halde. Once `|linebreaks` ile kaciriliyordu
        # (etiketler metin olarak gorunuyordu); artik XSS temizleyici
        # etiketi TAMAMEN kaldiriyor.
        self.assertNotIn('<script>alert(1)</script>', content)
        self.assertNotIn('&lt;script&gt;alert(1)&lt;/script&gt;', content)

    def test_article_body_script_removed(self):
        """Makale govdesi ham HTML olarak basildigi icin script etiketi
        calistirilabilir olmamali — temizleyici onu kaldirmali."""
        guvenli = Icerik.objects.create(
            baslik='Makale XSS',
            yazi='<p>Onceki metin</p><script>alert(1)</script><p>Sonraki metin</p>',
            yazar=self.author,
            kategori=self.kategori,
            tur='haber',
        )
        response = self.client.get(guvenli.get_absolute_url())
        content = response.content.decode('utf-8')
        self.assertNotIn('<script>alert(1)</script>', content)
        self.assertNotIn('&lt;script&gt;', content)
        # Zararsiz icerik korunmali
        self.assertIn('<p>Onceki metin</p>', content)
        self.assertIn('<p>Sonraki metin</p>', content)

    def test_article_body_still_renders_html(self):
        response = self.client.get(self.haber.get_absolute_url())
        self.assertContains(response, '<p>Guvenli makale</p>', html=False)

    def test_content_delete_rejects_get(self):
        self.client.force_login(self.author)
        response = self.client.get(reverse('sil', args=[self.soru.id]))
        self.assertEqual(response.status_code, 405)
        self.assertTrue(Icerik.objects.filter(pk=self.soru.pk).exists())

    def test_content_delete_post_works(self):
        self.client.force_login(self.author)
        response = self.client.post(
            reverse('sil', args=[self.soru.id]),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Icerik.objects.filter(pk=self.soru.pk).exists())

    def test_comment_delete_rejects_get(self):
        yorum = Yorum.objects.create(icerik=self.soru, yazar=self.author, mesaj='silinecek')
        self.client.force_login(self.author)
        response = self.client.get(reverse('yorum_sil', args=[yorum.id]))
        self.assertEqual(response.status_code, 405)
        self.assertTrue(Yorum.objects.filter(pk=yorum.pk).exists())

    def test_timeout_blocks_like(self):
        self.author.profil.timeout_until = timezone.now() + timedelta(days=1)
        self.author.profil.save(update_fields=['timeout_until'])
        self.client.force_login(self.author)
        response = self.client.post(
            reverse('icerik_begen', args=[self.haber.id]),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.haber.begenenler.filter(pk=self.author.pk).exists())

    def test_timeout_blocks_meal_add(self):
        self.author.profil.timeout_until = timezone.now() + timedelta(days=1)
        self.author.profil.save(update_fields=['timeout_until'])
        self.client.force_login(self.author)
        response = self.client.post(
            reverse('ogun_ekle'),
            {
                'tarih': timezone.localdate().isoformat(),
                'ogun_tipi': 'sabah',
                'besin_isim': 'Elma',
                'miktar': '100',
                'kalori': '50',
                'protein': '0',
                'karbonhidrat': '10',
                'yag': '0',
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(response.status_code, 403)

    def test_anonymous_comment_does_not_500(self):
        response = self.client.post(self.soru.get_absolute_url(), {'mesaj': 'anon'})
        self.assertEqual(response.status_code, 302)
        self.assertIn('/giris/', response['Location'])
        self.assertFalse(Yorum.objects.filter(icerik=self.soru, mesaj='anon').exists())

    def test_hidden_content_404_for_others_visible_to_author(self):
        self.soru.durum = YAYIN_DURUMU_GIZLI
        self.soru.save(update_fields=['durum'])

        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.soru.get_absolute_url()).status_code, 404)

        self.client.force_login(self.author)
        response = self.client.get(self.soru.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'yayında değil')

    def test_timeline_hides_unpublished_content(self):
        self.soru.durum = YAYIN_DURUMU_GIZLI
        self.soru.save(update_fields=['durum'])
        self.client.force_login(self.other)
        response = self.client.get(reverse('profil', args=[self.author.username]))
        self.assertNotContains(response, self.soru.baslik)

    def test_content_like_activity_link_has_no_odak(self):
        self.haber.begenenler.add(self.other)
        self.client.force_login(self.other)
        response = self.client.get(reverse('profil', args=[self.other.username]))
        self.assertContains(response, self.haber.get_absolute_url())
        self.assertNotContains(response, f'{self.haber.get_absolute_url()}?odak=')

    def test_email_uniqueness_is_case_insensitive(self):
        form = KullaniciKayitFormu(data={
            'username': 'yeni',
            'email': 'YAZAR@example.com',
            'password1': 'GucluParola123!',
            'password2': 'GucluParola123!',
        })
        self.assertFalse(form.is_valid())
        self.assertIn('email', form.errors)
        self.assertEqual(normalize_email('  Ali@X.com '), 'ali@x.com')

    def test_signup_limit_shared_integer_counter(self):
        from django.test import RequestFactory
        factory = RequestFactory()
        request = factory.post('/kayit/')
        request.META['REMOTE_ADDR'] = '203.0.113.9'
        self.assertFalse(is_signup_limited(request))
        for _ in range(SIGNUP_RATE_LIMIT_MAX):
            increment_signup_count(request)
        self.assertTrue(is_signup_limited(request))

    @patch('allauth.account.models.EmailAddress.send_confirmation')
    def test_email_change_keeps_old_until_confirmed(self, _mock_send):
        self.client.force_login(self.author)
        EmailAddress.objects.create(
            user=self.author, email=self.author.email, verified=True, primary=True,
        )
        response = self.client.post(reverse('profil_duzenle'), {
            'username': self.author.username,
            'first_name': '',
            'last_name': '',
            'email': 'yeni@example.com',
            'hakkinda': '',
            'boy': '180',
            'kilo': '80',
            'hedef_kilo': '75',
            'fitness_hedefi': 'Yağ kaybı',
            'gunluk_su_hedefi_ml': '2500',
        })
        self.assertEqual(response.status_code, 302)
        self.author.refresh_from_db()
        self.assertEqual(self.author.email, 'yazar@example.com')
        pending = EmailAddress.objects.get(user=self.author, email='yeni@example.com')
        self.assertFalse(pending.verified)

        confirm_url = reverse(
            'email_confirm_magic',
            args=[EmailConfirmationHMAC.create(pending).key],
        )
        self.client.post(confirm_url)
        self.author.refresh_from_db()
        self.assertEqual(self.author.email, 'yeni@example.com')

    def test_logout_rejects_get(self):
        self.client.force_login(self.author)
        response = self.client.get(reverse('cikis'))
        self.assertEqual(response.status_code, 405)
        self.assertTrue(response.wsgi_request.user.is_authenticated)

    def test_logout_post_clears_session(self):
        self.client.force_login(self.author)
        response = self.client.post(reverse('cikis'))
        self.assertRedirects(response, reverse('anasayfa'), fetch_redirect_response=False)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_navbar_logout_is_post_form(self):
        self.client.force_login(self.author)
        response = self.client.get(reverse('anasayfa'))
        self.assertContains(response, 'action="' + reverse('cikis') + '"')
        self.assertContains(response, 'method="post"')
        self.assertNotContains(response, 'href="' + reverse('cikis') + '"')

    def test_viewport_allows_zoom(self):
        response = self.client.get(reverse('anasayfa'))
        content = response.content.decode('utf-8')
        self.assertIn('width=device-width, initial-scale=1.0', content)
        self.assertNotIn('user-scalable=no', content)
        self.assertNotIn('maximum-scale=1.0', content)

    def test_login_page_accepts_email_label(self):
        response = self.client.get(reverse('giris'))
        self.assertContains(response, 'Kullanıcı adı veya e-posta')
        self.assertNotContains(response, '>Kullanıcı Adı<')

    def test_sablon_yorumlari_sayfaya_sizmaz(self):
        """Django'da {# ... #} yorumu YALNIZCA tek satırda olabilir.

        Çok satırlı bir {# ... #} yorumu lexer tarafından EŞLEŞTİRİLMEZ ve
        yorum metni sayfaya basılı kalır. Bu regresyon bir kez gerçekleşti
        (detay_soru.html) ve hiçbir test yakalamamıştı.
        """
        for url in (
            self.soru.get_absolute_url(),
            self.haber.get_absolute_url(),
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                content = response.content.decode('utf-8')
                self.assertNotIn('{#', content)
                self.assertNotIn('{% comment %}', content)
                self.assertNotIn('{% endcomment %}', content)
