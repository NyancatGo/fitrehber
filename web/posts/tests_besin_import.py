import json
from decimal import Decimal
from io import StringIO
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from .besin_import import import_foods
from .models import Besin, BesinAlias, BesinPorsiyon, OgunKaydi


class BesinImportTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.data_dir = self.tmp.name
        Besin.objects.all().delete()
        self._write_json('foods_cleaned.json', [
            {
                'id': 'generic-oat',
                'isim': 'Yulaf Ezmesi',
                'isim_ingilizce': 'Oats',
                'kalori100g': 389,
                'protein100g': 16.9,
                'karbonhidrat100g': 66.3,
                'yag100g': 6.9,
                'lif100g': 10.6,
                'isVerified': True,
            },
        ])
        self._write_json('foods_brands_tr.json', [
            {
                'id': '8690000000001',
                'isim': 'Proteinli Sut',
                'isim_ingilizce': 'Protein Milk',
                'brand': 'Fit Marka',
                'kalori100g': 72,
                'protein100g': 7.5,
                'karbonhidrat100g': 4.8,
                'yag100g': 1.5,
                'sodyum100g': 45,
                'isVerified': True,
            },
        ])

    def tearDown(self):
        self.tmp.cleanup()

    def _write_json(self, filename, rows):
        with open(f'{self.data_dir}/{filename}', 'w', encoding='utf-8') as fh:
            json.dump(rows, fh)

    def test_import_backfills_generic_adds_brand_and_is_idempotent(self):
        Besin.objects.create(
            isim='Yulaf Ezmesi',
            kalori_100g=389,
            protein_100g=Decimal('16.9'),
            karbonhidrat_100g=Decimal('66.3'),
            yag_100g=Decimal('6.9'),
            is_verified=False,
        )

        stats = import_foods(Besin, self.data_dir)

        self.assertEqual(stats, {
            'toplam': 2,
            'yeni': 1,
            'guncellenen': 1,
            'degismeyen': 0,
        })
        self.assertEqual(Besin.objects.count(), 2)

        generic = Besin.objects.get(kaynak_id='generic-oat')
        self.assertEqual(generic.isim_ingilizce, 'Oats')
        self.assertTrue(generic.is_verified)
        self.assertEqual(generic.barkod, None)
        self.assertEqual(generic.lif_100g, Decimal('10.6'))
        generic_portions = list(BesinPorsiyon.objects.filter(besin=generic))
        self.assertTrue(generic_portions)
        self.assertEqual(generic_portions[0].sira, 0)
        self.assertEqual(
            [p.isim for p in generic_portions if p.varsayilan],
            ['Porsiyon'],
        )
        self.assertTrue(
            BesinAlias.objects.filter(besin=generic, isim='Yulaf Ezmesi').exists()
        )

        brand = Besin.objects.get(kaynak_id='8690000000001')
        self.assertEqual(brand.barkod, '8690000000001')
        self.assertEqual(brand.marka, 'Fit Marka')

        second = import_foods(Besin, self.data_dir)

        self.assertEqual(second, {
            'toplam': 2,
            'yeni': 0,
            'guncellenen': 0,
            'degismeyen': 2,
        })
        self.assertEqual(Besin.objects.count(), 2)

    def test_import_backfills_source_less_turkish_name_without_duplicate(self):
        self._write_json('foods_cleaned.json', [
            {
                'id': 'generic-sipsak-salam',
                'isim': 'Şipşak Salam',
                'isim_ingilizce': 'Sipsak Salami',
                'kalori100g': 236,
                'protein100g': 15.4,
                'karbonhidrat100g': 3.1,
                'yag100g': 17.2,
                'isVerified': True,
            },
        ])
        self._write_json('foods_brands_tr.json', [])
        existing = Besin.objects.create(
            isim='Şipşak Salam',
            kalori_100g=230,
            protein_100g=Decimal('15.0'),
            karbonhidrat_100g=Decimal('3.0'),
            yag_100g=Decimal('17.0'),
            is_verified=False,
        )

        stats = import_foods(Besin, self.data_dir)

        self.assertEqual(stats, {
            'toplam': 1,
            'yeni': 0,
            'guncellenen': 1,
            'degismeyen': 0,
        })
        self.assertEqual(Besin.objects.count(), 1)
        existing.refresh_from_db()
        self.assertEqual(existing.kaynak_id, 'generic-sipsak-salam')
        self.assertEqual(existing.isim_ingilizce, 'Sipsak Salami')
        self.assertEqual(existing.kalori_100g, 236)

    def test_dry_run_reports_without_writing(self):
        stats = import_foods(Besin, self.data_dir, dry_run=True)

        self.assertEqual(stats['toplam'], 2)
        self.assertEqual(stats['yeni'], 2)
        self.assertEqual(Besin.objects.count(), 0)

    def test_sync_besin_porsiyonlari_command_refreshes_existing_portions(self):
        besin = Besin.objects.create(
            isim='Yulaf Ezmesi',
            kalori_100g=389,
            protein_100g=Decimal('16.9'),
            karbonhidrat_100g=Decimal('66.3'),
            yag_100g=Decimal('6.9'),
            is_verified=True,
        )
        BesinPorsiyon.objects.create(
            besin=besin,
            isim='Porsiyon',
            gram_esdegeri=Decimal('999.0'),
            varsayilan=False,
            sira=99,
        )
        out = StringIO()

        call_command('sync_besin_porsiyonlari', stdout=out)

        porsiyon = BesinPorsiyon.objects.get(besin=besin, isim='Porsiyon')
        self.assertEqual(porsiyon.gram_esdegeri, Decimal('40.0'))
        self.assertTrue(porsiyon.varsayilan)
        self.assertEqual(porsiyon.sira, 20)
        standart = BesinPorsiyon.objects.get(
            besin=besin,
            isim='Porsiyon (Standart - 30g)',
        )
        self.assertEqual(standart.gram_esdegeri, Decimal('30.0'))
        self.assertFalse(standart.varsayilan)
        self.assertEqual(standart.sira, 30)
        self.assertTrue(
            BesinPorsiyon.objects.filter(besin=besin, isim='Yemek Kaşığı').exists()
        )
        self.assertIn('toplam 1, degisen 1, degismeyen 0', out.getvalue())

    def test_cleanup_waspco_seed_data_deletes_only_unused_stale_rows(self):
        user = get_user_model().objects.create_user(
            username='food-test-user',
            password='test-pass',
        )
        replacement = Besin.objects.create(
            isim='Waspco Kurabiye Aromalı Protein Bar 40g',
            kaynak_id='8682125461009',
            barkod='8682125461009',
            kalori_100g=350,
            protein_100g=Decimal('20.0'),
            karbonhidrat_100g=Decimal('45.5'),
            yag_100g=Decimal('16.5'),
        )
        unused_stale = Besin.objects.create(
            isim='Waspco X20 Protein Bar Cookie Flavor',
            kaynak_id='8682125461397',
            barkod='8682125461397',
            kalori_100g=328,
            protein_100g=Decimal('20.0'),
            karbonhidrat_100g=Decimal('45.6'),
            yag_100g=Decimal('16.5'),
        )
        used_stale = Besin.objects.create(
            isim='Waspco Protein Stick Bitesize',
            kaynak_id='8682125461212',
            barkod='8682125461212',
            kalori_100g=430,
            protein_100g=Decimal('23.0'),
            karbonhidrat_100g=Decimal('48.3'),
            yag_100g=Decimal('14.5'),
        )
        OgunKaydi.objects.create(
            user=user,
            tarih='2026-06-20',
            ogun_tipi='atistirmalik',
            besin=used_stale,
            besin_isim=used_stale.isim,
            miktar=Decimal('40.0'),
            miktar_birimi='g',
            kalori=172,
            protein=Decimal('9.2'),
            karbonhidrat=Decimal('19.3'),
            yag=Decimal('5.8'),
        )

        out = StringIO()
        call_command('prune_waspco_seed_data', '--apply', stdout=out)

        self.assertFalse(Besin.objects.filter(pk=unused_stale.pk).exists())
        self.assertTrue(Besin.objects.filter(pk=used_stale.pk).exists())
        self.assertTrue(Besin.objects.filter(pk=replacement.pk).exists())
        self.assertIn('deleted 1', out.getvalue())
        self.assertIn('skipped_used 1', out.getvalue())

    def test_besin_porsiyon_save_keeps_single_default_per_food(self):
        besin = Besin.objects.create(
            isim='Yulaf Ezmesi',
            kalori_100g=389,
            protein_100g=Decimal('16.9'),
            karbonhidrat_100g=Decimal('66.3'),
            yag_100g=Decimal('6.9'),
            is_verified=True,
        )
        diger_besin = Besin.objects.create(
            isim='Muz',
            kalori_100g=89,
            protein_100g=Decimal('1.1'),
            karbonhidrat_100g=Decimal('22.8'),
            yag_100g=Decimal('0.3'),
            is_verified=True,
        )
        ilk = BesinPorsiyon.objects.create(
            besin=besin,
            isim='Porsiyon',
            gram_esdegeri=Decimal('40.0'),
            varsayilan=True,
            sira=10,
        )
        ikinci = BesinPorsiyon.objects.create(
            besin=besin,
            isim='Su Bardağı',
            gram_esdegeri=Decimal('90.0'),
            varsayilan=True,
            sira=20,
        )
        diger = BesinPorsiyon.objects.create(
            besin=diger_besin,
            isim='Adet',
            gram_esdegeri=Decimal('120.0'),
            varsayilan=True,
            sira=10,
        )

        ilk.refresh_from_db()
        ikinci.refresh_from_db()
        diger.refresh_from_db()

        self.assertFalse(ilk.varsayilan)
        self.assertTrue(ikinci.varsayilan)
        self.assertTrue(diger.varsayilan)


class MikrobesinNullTests(TestCase):
    """Olculmemis mikrobesin 0 olarak YAZILMAMALI.

    Fark anlamlidir: NULL "olculmedi", 0 ise "hic icermiyor". Eskiden import
    null gelen her mikrobesini 0 yaziyordu; veritabani olcmedigi degerler icin
    sifir iddia ediyordu (orn. Imam Bayildi sodyum = 0 mg).
    """

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.data_dir = self.tmp.name
        Besin.objects.all().delete()

    def tearDown(self):
        self.tmp.cleanup()

    def _yaz(self, rows):
        with open(f'{self.data_dir}/foods_ev_yemekleri.json', 'w', encoding='utf-8') as fh:
            json.dump(rows, fh, ensure_ascii=False)

    def test_null_mikrobesin_null_kalir(self):
        self._yaz([{
            'id': 'null-test-1', 'isim': 'Test Yemegi',
            'kalori100g': 100, 'protein100g': 5.0,
            'karbonhidrat100g': 10.0, 'yag100g': 4.0,
            'sodyum100g': None, 'lif100g': None, 'seker100g': None,
        }])
        import_foods(Besin, self.data_dir)

        b = Besin.objects.get(kaynak_id='null-test-1')
        self.assertIsNone(b.sodyum_100g)
        self.assertIsNone(b.lif_100g)
        self.assertIsNone(b.seker_100g)

    def test_gercek_sifir_sifir_kalir(self):
        """0 yazilmissa 0 kalmali — null ile karistirilmamali."""
        self._yaz([{
            'id': 'null-test-2', 'isim': 'Sifir Testi',
            'kalori100g': 100, 'protein100g': 5.0,
            'karbonhidrat100g': 10.0, 'yag100g': 4.0,
            'kolesterol100g': 0,
        }])
        import_foods(Besin, self.data_dir)

        self.assertEqual(Besin.objects.get(kaynak_id='null-test-2').kolesterol_100g, Decimal('0.0'))

    def test_makrolar_null_kabul_etmez(self):
        """Makrolar zorunlu; null gelirse 0'a duser (model null kabul etmiyor)."""
        self._yaz([{
            'id': 'null-test-3', 'isim': 'Makro Testi',
            'kalori100g': 100, 'protein100g': None,
            'karbonhidrat100g': 10.0, 'yag100g': 4.0,
        }])
        import_foods(Besin, self.data_dir)

        self.assertEqual(Besin.objects.get(kaynak_id='null-test-3').protein_100g, Decimal('0.0'))


class CuratedAliasTests(TestCase):
    """Veri dosyasindaki `_aliaslar` BesinAlias'a islenmeli.

    sync_aliases_for_food yalnizca besinin ADINDAN turetilebilenleri uretiyor;
    elle yazilmis eşanlamlilar ("alinazik", "mihlama") goruluyordu ama
    yaziliyor degildi — %73'u kayboluyordu.
    """

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.data_dir = self.tmp.name
        Besin.objects.all().delete()

    def tearDown(self):
        self.tmp.cleanup()

    def _yaz(self, aliaslar):
        rows = [{
            'id': 'alias-test-1', 'isim': 'Ali Nazik',
            'kalori100g': 96, 'protein100g': 6.2,
            'karbonhidrat100g': 4.6, 'yag100g': 5.7,
            '_aliaslar': aliaslar,
        }]
        with open(f'{self.data_dir}/foods_ev_yemekleri.json', 'w', encoding='utf-8') as fh:
            json.dump(rows, fh, ensure_ascii=False)

    def test_curated_alias_yazilir(self):
        self._yaz(['alinazik', 'ali nazik kebabi'])
        import_foods(Besin, self.data_dir)

        b = Besin.objects.get(kaynak_id='alias-test-1')
        normalize = {a.normalized for a in b.aliases.all()}
        self.assertIn('alinazik', normalize)
        self.assertIn('ali nazik kebabi', normalize)
        self.assertTrue(b.aliases.filter(source='curated').exists())

    def test_kayit_degismese_de_alias_uygulanir(self):
        """Veri dosyasina sonradan alias eklenirse kayit 'degismeyen' sayilir
        ama alias yine de yazilmali."""
        self._yaz([])
        import_foods(Besin, self.data_dir)
        b = Besin.objects.get(kaynak_id='alias-test-1')
        self.assertFalse(b.aliases.filter(normalized='alinazik').exists())

        self._yaz(['alinazik'])
        stats = import_foods(Besin, self.data_dir)

        self.assertEqual(stats['guncellenen'], 0)  # kaydin kendisi degismedi
        self.assertTrue(b.aliases.filter(normalized='alinazik').exists())

    def test_tekrar_calistirmak_zararsiz(self):
        self._yaz(['alinazik'])
        import_foods(Besin, self.data_dir)
        import_foods(Besin, self.data_dir)

        b = Besin.objects.get(kaynak_id='alias-test-1')
        self.assertEqual(b.aliases.filter(normalized='alinazik').count(), 1)
