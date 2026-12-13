import json
from datetime import timedelta
from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest import mock

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from .besin_quality import audit_json_foods
from .models import (
    KALITE_BAYRAGI_AKTIF,
    KALITE_BAYRAGI_COZULDU,
    KAYNAK_KAYDI_AKTARILDI,
    KAYNAK_KAYDI_BEKLEMEDE,
    Besin,
    BesinAlias,
    BesinAramaIhtiyaci,
    BesinAramaLog,
    BesinKaliteBayragi,
    BesinKaynakKaydi,
)


class BesinQualityAuditTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.data_dir = self.tmp.name
        self._write('foods_cleaned.json', [
            {
                'id': 'dup-food',
                'isim': 'Test Besin',
                'kalori100g': 250,
                'protein100g': 0,
                'karbonhidrat100g': 0,
                'yag100g': 0,
                'isVerified': True,
            },
            {
                'id': 'dup-food',
                'isim': 'Test Besin Tekrar',
                'kalori100g': 100,
                'protein100g': 60,
                'karbonhidrat100g': 60,
                'yag100g': 0,
                'isVerified': True,
            },
            {
                'id': 'high-fiber-spice',
                'isim': 'Test Baharat',
                'kalori100g': 277,
                'protein100g': 6.1,
                'karbonhidrat100g': 65.1,
                'yag100g': 12.8,
                'lif100g': 33.4,
                'isVerified': True,
            },
            {
                'id': 'polyol-gum',
                'isim': 'First Test Sakiz',
                'kalori100g': 37,
                'protein100g': 0.4,
                'karbonhidrat100g': 63.6,
                'yag100g': 0,
                'seker100g': 0.1,
                'isVerified': False,
            },
        ])
        self._write('foods_brands_tr.json', [
            {
                'id': '8690000000001',
                'isim': 'Sekerli Urun',
                'brand': '',
                'kalori100g': 120,
                'protein100g': 1,
                'karbonhidrat100g': 5,
                'yag100g': 2,
                'seker100g': 20,
                'doymus_yag100g': 1,
                'isVerified': False,
            },
        ])

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, filename, rows):
        with open(f'{self.data_dir}/{filename}', 'w', encoding='utf-8') as fh:
            json.dump(rows, fh)

    def test_audit_json_foods_reports_core_v1_quality_issues(self):
        report = audit_json_foods(self.data_dir)
        codes = report['issue_counts']

        self.assertEqual(report['record_count'], 5)
        self.assertEqual(codes['duplicate_source_id'], 2)
        self.assertEqual(codes['calories_without_macros'], 1)
        self.assertEqual(codes['macro_sum_over_100g'], 1)
        self.assertEqual(codes['sugar_over_carbs'], 1)
        self.assertEqual(codes['possible_polyol_energy'], 1)
        self.assertEqual(codes['brand_missing'], 1)
        self.assertNotIn('fiber_much_higher_than_carbs', codes)

    def test_management_command_runs_text_report(self):
        from io import StringIO

        out = StringIO()
        call_command(
            'audit_besinler',
            source='json',
            data_dir=self.data_dir,
            stdout=out,
            limit=1,
        )

        text = out.getvalue()
        self.assertIn('Food quality audit (json)', text)
        self.assertIn('duplicate_source_id', text)

    def test_fiber_energy_and_concentrated_sodium_are_not_false_warnings(self):
        self._write('foods_cleaned.json', [
            {
                'id': 'high-fiber-coffee',
                'isim': 'Filtre Kahve',
                'kalori100g': 324,
                'protein100g': 14.2,
                'karbonhidrat100g': 12.5,
                'yag100g': 11.8,
                'lif100g': 55.5,
                'isVerified': True,
            },
        ])
        self._write('foods_brands_tr.json', [
            {
                'id': '8680000000001',
                'isim': 'Test Tavuk Suyu Bulyon',
                'brand': 'Test',
                'kalori100g': 232,
                'protein100g': 8.2,
                'karbonhidrat100g': 29.6,
                'yag100g': 8.9,
                'sodyum100g': 20338,
                'isVerified': False,
            },
        ])

        report = audit_json_foods(self.data_dir)
        codes = report['issue_counts']

        self.assertNotIn('macro_energy_mismatch', codes)
        self.assertNotIn('sodium_high', codes)
        self.assertEqual(codes['sodium_high_concentrated_product'], 1)

    def test_polyol_profile_and_unlisted_fiber_are_classified_as_info(self):
        self._write('foods_cleaned.json', [
            {
                'id': 'cinnamon-without-fiber-row',
                'isim': 'Test Tarcin',
                'kalori100g': 270,
                'protein100g': 7,
                'karbonhidrat100g': 31,
                'yag100g': 2.6,
                'lif100g': 0,
                'isVerified': True,
            },
        ])
        self._write('foods_brands_tr.json', [
            {
                'id': '8680000000002',
                'isim': 'Test Stick',
                'brand': 'Test',
                'kalori100g': 150,
                'protein100g': 0,
                'karbonhidrat100g': 60.5,
                'yag100g': 0,
                'seker100g': 0,
                'isVerified': False,
            },
        ])

        report = audit_json_foods(self.data_dir)
        codes = report['issue_counts']

        self.assertNotIn('macro_energy_mismatch', codes)
        self.assertEqual(codes['possible_unlisted_fiber_energy'], 1)
        self.assertEqual(codes['possible_polyol_energy'], 1)

    def test_known_source_conflicts_are_manual_review_info(self):
        self._write('foods_cleaned.json', [])
        self._write('foods_brands_tr.json', [
            {
                'id': '8691520103122',
                'isim': '2024/8/16 Aytac',
                'brand': '2024/8/16',
                'kalori100g': 2,
                'protein100g': 5,
                'karbonhidrat100g': 2,
                'yag100g': 10,
                'isVerified': False,
            },
        ])

        report = audit_json_foods(self.data_dir)
        codes = report['issue_counts']

        self.assertEqual(codes['manual_review_required_macro_energy'], 1)
        self.assertNotIn('macro_energy_mismatch', codes)

    def test_refresh_besin_quality_persists_score_and_resolves_flags(self):
        besin = Besin.objects.create(
            isim='Kalori Bos Makro',
            kalori_100g=250,
            protein_100g=Decimal('0.0'),
            karbonhidrat_100g=Decimal('0.0'),
            yag_100g=Decimal('0.0'),
            is_verified=False,
        )

        call_command('refresh_besin_quality', persist=True)

        besin.refresh_from_db()
        self.assertLess(besin.quality_score, 100)
        self.assertEqual(besin.quality_status, 'needs_review')
        flag = BesinKaliteBayragi.objects.get(besin=besin, code='calories_without_macros')
        self.assertEqual(flag.status, KALITE_BAYRAGI_AKTIF)
        self.assertTrue(BesinAlias.objects.filter(besin=besin, isim='Kalori Bos Makro').exists())

        besin.protein_100g = Decimal('20.0')
        besin.karbonhidrat_100g = Decimal('20.0')
        besin.yag_100g = Decimal('10.0')
        besin.save()
        call_command('refresh_besin_quality', persist=True)

        flag.refresh_from_db()
        besin.refresh_from_db()
        self.assertEqual(flag.status, KALITE_BAYRAGI_COZULDU)
        self.assertGreaterEqual(besin.quality_score, 85)

    def test_openfoodfacts_ingest_and_promote_are_idempotent(self):
        Besin.objects.all().delete()
        self._write('off.json', [
            {
                'id': '8699999999999',
                'isim': 'Fit Marka Protein Sut',
                'isim_ingilizce': 'Protein Milk',
                'brand': 'Fit Marka',
                'kalori100g': 100,
                'protein100g': 10,
                'karbonhidrat100g': 10,
                'yag100g': 4,
                'isVerified': False,
            },
        ])

        call_command('ingest_openfoodfacts', input_path=f'{self.data_dir}/off.json')
        call_command('ingest_openfoodfacts', input_path=f'{self.data_dir}/off.json')

        kaynak = BesinKaynakKaydi.objects.get(source_id='8699999999999')
        self.assertEqual(kaynak.durum, KAYNAK_KAYDI_BEKLEMEDE)
        self.assertGreaterEqual(kaynak.quality_score, 85)

        call_command('promote_besin_kaynaklari')
        call_command('promote_besin_kaynaklari')

        self.assertEqual(Besin.objects.filter(kaynak_id='8699999999999').count(), 1)
        kaynak.refresh_from_db()
        self.assertEqual(kaynak.durum, KAYNAK_KAYDI_AKTARILDI)
        besin = Besin.objects.get(kaynak_id='8699999999999')
        self.assertEqual(kaynak.besin, besin)
        self.assertTrue(BesinAlias.objects.filter(besin=besin, isim='Fit Marka Protein Sut').exists())

    def test_promote_default_requires_90_score(self):
        Besin.objects.all().delete()
        BesinKaynakKaydi.objects.create(
            source_type='openfoodfacts',
            source_id='8690000000085',
            barkod='8690000000085',
            isim='Sinirda Kalite Urunu',
            marka='Fit Marka',
            raw_payload={},
            normalized_payload={
                'isim': 'Sinirda Kalite Urunu',
                'isim_ingilizce': '',
                'marka': 'Fit Marka',
                'barkod': '8690000000085',
                'kaynak_id': '8690000000085',
                'kalori_100g': 120,
                'protein_100g': '8.0',
                'karbonhidrat_100g': '15.0',
                'yag_100g': '4.0',
                'is_verified': False,
                'source_type': 'openfoodfacts',
            },
            quality_score=85,
            quality_status='good',
            quality_issues=[],
            durum=KAYNAK_KAYDI_BEKLEMEDE,
        )

        call_command('promote_besin_kaynaklari')

        self.assertFalse(Besin.objects.filter(kaynak_id='8690000000085').exists())
        kaynak = BesinKaynakKaydi.objects.get(source_id='8690000000085')
        self.assertEqual(kaynak.durum, KAYNAK_KAYDI_BEKLEMEDE)

    def test_manual_contribution_stages_idempotently_without_publishing(self):
        from .besin_sources import stage_manual_contribution

        payload = {
            'isim': 'Ev Yogurdu',
            'kalori_100g': 95,
            'protein_100g': 5,
            'karbonhidrat_100g': 4,
            'yag_100g': 5,
        }

        kaynak, created, changed = stage_manual_contribution(payload, submitted_from='web')
        again, created_again, _ = stage_manual_contribution(payload, submitted_from='web')

        self.assertTrue(created)
        self.assertTrue(changed)
        self.assertFalse(created_again)
        self.assertEqual(kaynak.id, again.id)
        self.assertEqual(kaynak.source_type, 'manual')
        self.assertEqual(kaynak.submitted_from, 'web')
        self.assertGreaterEqual(kaynak.quality_score, 85)
        self.assertFalse(Besin.objects.filter(kaynak_id=kaynak.source_id).exists())

    def test_usda_ingest_and_promote_marks_official_generic_verified(self):
        Besin.objects.all().delete()
        self._write('usda.json', [
            {
                'fdcId': 12345,
                'description': 'Apple raw with skin',
                'dataType': 'Foundation',
                'foodNutrients': [
                    {'nutrientId': 1008, 'value': 52},
                    {'nutrientId': 1003, 'value': 0.3},
                    {'nutrientId': 1005, 'value': 13.8},
                    {'nutrientId': 1004, 'value': 0.2},
                    {'nutrientId': 1079, 'value': 2.4},
                    {'nutrientId': 2000, 'value': 10.4},
                ],
            },
        ])

        call_command('ingest_usda', input_path=f'{self.data_dir}/usda.json')

        kaynak = BesinKaynakKaydi.objects.get(source_type='usda', source_id='usda:12345')
        self.assertEqual(kaynak.normalized_payload['source_type'], 'usda')
        self.assertTrue(kaynak.normalized_payload['is_verified'])
        self.assertFalse(Besin.objects.filter(kaynak_id='usda:12345').exists())

        call_command('promote_besin_kaynaklari', min_score=90)

        besin = Besin.objects.get(kaynak_id='usda:12345')
        self.assertTrue(besin.is_verified)
        self.assertEqual(besin.source_type, 'usda')

    def test_openfoodfacts_barcode_lookup_stages_remote_product(self):
        from .besin_sources import stage_openfoodfacts_barcode

        class Response:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                return {
                    'status': 1,
                    'product': {
                        'code': '8690000000092',
                        'product_name_tr': 'Protein Sut',
                        'brands': 'Fit Marka',
                        'nutriments': {
                            'energy-kcal_100g': 100,
                            'proteins_100g': 10,
                            'carbohydrates_100g': 10,
                            'fat_100g': 4,
                        },
                    },
                }

        with mock.patch('posts.besin_sources.requests.get', return_value=Response()):
            result = stage_openfoodfacts_barcode('8690000000092', submitted_from='api')

        self.assertEqual(result['status'], 'staged')
        kaynak = BesinKaynakKaydi.objects.get(source_type='openfoodfacts', source_id='8690000000092')
        self.assertEqual(kaynak.submitted_from, 'api')
        self.assertEqual(kaynak.barkod, '8690000000092')

    def test_aggregate_arama_ihtiyaclari_since_keeps_full_history_counts(self):
        now = timezone.now()
        old_time = now - timedelta(days=3)
        for _ in range(3):
            log = BesinAramaLog.objects.create(
                query='Protein Puding',
                result_count=0,
                source='mobile',
            )
            BesinAramaLog.objects.filter(pk=log.pk).update(created_at=old_time)
        BesinAramaLog.objects.create(
            query='protein puding',
            result_count=0,
            source='mobile',
        )

        call_command(
            'aggregate_arama_ihtiyaclari',
            since=(now - timedelta(days=1)).isoformat(),
            min_count=1,
        )

        ihtiyac = BesinAramaIhtiyaci.objects.get(normalized_query='protein puding')
        self.assertEqual(ihtiyac.search_count, 4)

    def test_weekly_besin_data_batch_runs_quality_first_operation(self):
        from io import StringIO

        out = StringIO()
        with mock.patch(
            'posts.management.commands.weekly_besin_data_batch.call_command'
        ) as inner_call:
            call_command('weekly_besin_data_batch', stdout=out)

        names = [call.args[0] for call in inner_call.call_args_list]
        self.assertEqual(names, [
            'check',
            'audit_besinler',
            'refresh_besin_quality',
            'aggregate_arama_ihtiyaclari',
            'ingest_usda',
            'ingest_openfoodfacts',
            'promote_besin_kaynaklari',
            'promote_besin_kaynaklari',
            'sync_besin_porsiyonlari',
            'check',
        ])

        audit_kwargs = inner_call.call_args_list[1].kwargs
        self.assertEqual(audit_kwargs['source'], 'db')
        self.assertEqual(audit_kwargs['fail_level'], 'error')
        self.assertEqual(audit_kwargs['limit'], 20)

        usda_kwargs = inner_call.call_args_list[4].kwargs
        self.assertTrue(usda_kwargs['dry_run'])
        self.assertTrue(usda_kwargs['skip_if_unconfigured'])

        ingest_kwargs = inner_call.call_args_list[5].kwargs
        self.assertTrue(ingest_kwargs['dry_run'])

        promote_dry_run = inner_call.call_args_list[6].kwargs
        promote_persist = inner_call.call_args_list[7].kwargs
        self.assertTrue(promote_dry_run['dry_run'])
        self.assertFalse(promote_persist['dry_run'])
        self.assertEqual(promote_persist['min_score'], 90)
        self.assertEqual(promote_persist['limit'], 100)

    def test_weekly_besin_data_batch_can_skip_persist_promote_and_restart(self):
        from io import StringIO

        out = StringIO()
        with mock.patch(
            'posts.management.commands.weekly_besin_data_batch.call_command'
        ) as inner_call, mock.patch(
            'posts.management.commands.weekly_besin_data_batch.Path'
        ) as path_cls:
            call_command(
                'weekly_besin_data_batch',
                skip_promote=True,
                restart_passenger=True,
                min_score=95,
                promote_limit=25,
                min_count=5,
                audit_limit=12,
                stdout=out,
            )

        names = [call.args[0] for call in inner_call.call_args_list]
        self.assertEqual(names.count('promote_besin_kaynaklari'), 1)
        promote_kwargs = inner_call.call_args_list[6].kwargs
        self.assertTrue(promote_kwargs['dry_run'])
        self.assertEqual(promote_kwargs['min_score'], 95)
        self.assertEqual(promote_kwargs['limit'], 25)
        self.assertEqual(inner_call.call_args_list[1].kwargs['limit'], 12)
        self.assertEqual(inner_call.call_args_list[3].kwargs['min_count'], 5)
        path_cls.assert_called_once_with('passenger_wsgi.py')
        path_cls.return_value.touch.assert_called_once_with(exist_ok=True)
