"""Beslenme takibi: hedef hesaplama + endpoint testleri."""
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .beslenme_hesaplayici import VARSAYILAN_HEDEFLER, beslenme_hedefleri
from .beslenme_views import _son_kullanilan_besinler
from .models import Besin, BesinAlias, BesinAramaLog, BesinKaynakKaydi, BesinPorsiyon, GunlukBeslenmeSu, OgunKaydi


def _profil(**kwargs):
    """Hesaplayici icin hafif profil stub'u (DB'siz)."""
    base = dict(
        kilo=None, boy=None, cinsiyet='B', dogum_tarihi=None,
        fitness_hedefi='', gunluk_su_hedefi_ml=None,
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


class BeslenmeHedefleriTests(TestCase):
    def test_eksik_profil_varsayilan_doner(self):
        self.assertEqual(beslenme_hedefleri(None), dict(VARSAYILAN_HEDEFLER))
        self.assertEqual(beslenme_hedefleri(_profil()), dict(VARSAYILAN_HEDEFLER))
        # Sadece boy var, kilo yok -> yine varsayilan
        self.assertEqual(beslenme_hedefleri(_profil(boy=180)), dict(VARSAYILAN_HEDEFLER))

    def test_erkek_bmr_mifflin(self):
        # 80kg, 180cm, 30 yas, E: BMR=10*80+6.25*180-5*30+5=1780; TDEE*1.375=2447.5
        p = _profil(kilo=Decimal('80'), boy=Decimal('180'), cinsiyet='E',
                    dogum_tarihi=date(timezone.localdate().year - 30, 1, 1))
        h = beslenme_hedefleri(p)
        self.assertEqual(h['kalori'], round(1780 * 1.375))

    def test_kadin_dusuk_bmr(self):
        p_e = _profil(kilo=Decimal('70'), boy=Decimal('170'), cinsiyet='E',
                      dogum_tarihi=date(timezone.localdate().year - 25, 1, 1))
        p_k = _profil(kilo=Decimal('70'), boy=Decimal('170'), cinsiyet='K',
                      dogum_tarihi=date(timezone.localdate().year - 25, 1, 1))
        self.assertGreater(beslenme_hedefleri(p_e)['kalori'], beslenme_hedefleri(p_k)['kalori'])

    def test_hedef_zayiflama_kalori_dusurur(self):
        ortak = dict(kilo=Decimal('80'), boy=Decimal('180'), cinsiyet='E',
                     dogum_tarihi=date(timezone.localdate().year - 30, 1, 1))
        notr = beslenme_hedefleri(_profil(fitness_hedefi='Kondisyon', **ortak))['kalori']
        zayifla = beslenme_hedefleri(_profil(fitness_hedefi='Yağ kaybı', **ortak))['kalori']
        kas = beslenme_hedefleri(_profil(fitness_hedefi='Kas kazanımı', **ortak))['kalori']
        self.assertEqual(notr - zayifla, 300)
        self.assertEqual(kas - notr, 300)

    def test_makro_dagilimi_toplami(self):
        p = _profil(kilo=Decimal('80'), boy=Decimal('180'), cinsiyet='E',
                    dogum_tarihi=date(timezone.localdate().year - 30, 1, 1))
        h = beslenme_hedefleri(p)
        # P%30/4 + K%45/4 + Y%25/9 -> kcal olarak geri carpinca kaloriye yaklasmali
        kcal = h['protein'] * 4 + h['karbonhidrat'] * 4 + h['yag'] * 9
        self.assertAlmostEqual(kcal, h['kalori'], delta=2)

    def test_su_custom_vs_kilo(self):
        p_custom = _profil(kilo=Decimal('80'), boy=Decimal('180'), gunluk_su_hedefi_ml=3000)
        self.assertEqual(beslenme_hedefleri(p_custom)['su'], 3000)
        p_oto = _profil(kilo=Decimal('80'), boy=Decimal('180'))
        self.assertEqual(beslenme_hedefleri(p_oto)['su'], round(80 * 35))  # 2800


class BeslenmeEndpointTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('ayse', 'ayse@test.com', 'sifre1234')
        # OnboardingRedirectMiddleware onboard olmamis kullaniciyi yonlendirir.
        self.user.profil.is_onboarded = True
        self.user.profil.save(update_fields=['is_onboarded'])
        self.client.force_login(self.user)
        self.besin = Besin.objects.create(
            isim='Test Tavuk', isim_ingilizce='Test Chicken',
            marka='Fit Marka', barkod='TEST-BARKOD-001', kaynak_id='test-source-tavuk',
            kalori_100g=100,
            protein_100g=Decimal('20.0'), karbonhidrat_100g=Decimal('0.0'),
            yag_100g=Decimal('5.0'), is_verified=True,
        )
        self.bugun = timezone.localdate().strftime('%Y-%m-%d')

    def test_sayfa_giris_gerektirir(self):
        self.client.logout()
        resp = self.client.get(reverse('beslenme'))
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/giris/', resp['Location'])

    def test_sayfa_acilir(self):
        resp = self.client.get(reverse('beslenme'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Beslenme Takibi')

    def test_sayfa_mobil_ux_bilesenlerini_icerir(self):
        resp = self.client.get(reverse('beslenme'))
        self.assertContains(resp, 'id="bsl-akilli-ozet"')
        self.assertContains(resp, 'id="bsl-duzenle-modal"')
        self.assertContains(resp, 'id="bsl-sil-modal"')
        self.assertContains(resp, 'id="bsl-toast-wrap"')
        self.assertContains(resp, 'id="bsl-ogun-kisa"')
        self.assertContains(resp, 'id="bsl-son-besinler"')
        self.assertContains(resp, 'id="bsl-son-besinler-json"')
        self.assertContains(resp, 'id="bsl-son-temizle"')  # son kullanilanlari temizle
        self.assertContains(resp, 'function renderOgunKisa')
        self.assertContains(resp, 'function renderSonBesinler')
        self.assertContains(resp, 'function hizliBesinEkle')
        self.assertContains(resp, 'function sonBesineTasi')
        self.assertContains(resp, 'data-onceki-gun-kopyala')
        self.assertContains(resp, '/beslenme/ogunleri-kopyala/')
        self.assertContains(resp, 'onceki_gun_ogun_sayisi')
        self.assertContains(resp, 'id="bsl-custom-katki"')
        self.assertContains(resp, 'let sonBesinler')
        self.assertContains(resp, 'data-ogun-git')
        self.assertContains(resp, 'data-ogun-bos')
        self.assertContains(resp, 'aria-busy="false"')
        self.assertContains(resp, 'function aramaDurumu')
        self.assertContains(resp, 'let aramaSeri')
        self.assertNotContains(resp, 'prompt(')
        self.assertNotContains(resp, 'Bu kaydı silmek istiyor musun?')
        self.assertNotContains(resp, 'bsl-scroll-locked')
        self.assertNotContains(resp, 'bslModalScrollKilitle')

    def test_besin_katki_staging_kaydi_olusturur(self):
        resp = self.client.post(reverse('besin_katki'), {
            'isim': 'Ev Yogurdu',
            'kalori_100g': '95',
            'protein_100g': '5',
            'karbonhidrat_100g': '4',
            'yag_100g': '5',
        })

        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        kaynak = BesinKaynakKaydi.objects.get(pk=data['source_record_id'])
        self.assertEqual(kaynak.source_type, 'manual')
        self.assertEqual(kaynak.submitted_by, self.user)
        self.assertEqual(kaynak.submitted_from, 'web')
        self.assertFalse(Besin.objects.filter(kaynak_id=kaynak.source_id).exists())

    def test_sayfa_son_kullanilan_besinleri_gonderir(self):
        self.client.post(reverse('ogun_ekle'), {
            'tarih': self.bugun, 'ogun_tipi': 'sabah',
            'besin_id': self.besin.id, 'miktar': '200',
        })
        resp = self.client.get(reverse('beslenme'))
        self.assertContains(resp, 'id="bsl-son-besinler-json"')
        self.assertContains(resp, 'Test Tavuk')
        self.assertContains(resp, 'kalori_100g')

    def test_son_kullanilan_besinler_benzersiz_ve_son_miktari_doner(self):
        self.client.post(reverse('ogun_ekle'), {
            'tarih': self.bugun, 'ogun_tipi': 'sabah',
            'besin_id': self.besin.id, 'miktar': '100',
        })
        self.client.post(reverse('ogun_ekle'), {
            'tarih': self.bugun, 'ogun_tipi': 'ogle',
            'besin_id': self.besin.id, 'miktar': '250',
        })
        son = _son_kullanilan_besinler(self.user)
        self.assertEqual(len([b for b in son if b.get('besin_id') == self.besin.id]), 1)
        self.assertEqual(son[0]['isim'], 'Test Tavuk')
        self.assertEqual(son[0]['miktar'], 250.0)
        self.assertEqual(son[0]['kalori'], 250)

    def test_son_kullanilan_besinler_porsiyon_bilgisini_korur(self):
        porsiyon = BesinPorsiyon.objects.create(
            besin=self.besin,
            isim='Porsiyon',
            gram_esdegeri=Decimal('120.0'),
            varsayilan=True,
            sira=10,
        )
        self.client.post(reverse('ogun_ekle'), {
            'tarih': self.bugun, 'ogun_tipi': 'sabah',
            'besin_id': self.besin.id, 'porsiyon_id': porsiyon.id, 'miktar': '1',
        })

        son = _son_kullanilan_besinler(self.user)

        self.assertEqual(son[0]['porsiyon_id'], porsiyon.id)
        self.assertEqual(son[0]['porsiyon_isim'], 'Porsiyon')
        self.assertEqual(son[0]['porsiyon_gram_esdegeri'], 120.0)
        self.assertEqual(son[0]['miktar'], 1.0)
        self.assertEqual(son[0]['kalori'], 120)

    def test_son_kullanilan_custom_besinler_isme_gore_benzersizdir(self):
        for miktar, kcal in [('1', '120'), ('2', '240')]:
            self.client.post(reverse('ogun_ekle'), {
                'tarih': self.bugun, 'ogun_tipi': 'atistirmalik',
                'besin_isim': 'Ev Corbasi', 'miktar': miktar,
                'kalori': kcal, 'protein': '5', 'karbonhidrat': '20', 'yag': '3',
            })
        son = _son_kullanilan_besinler(self.user)
        customlar = [b for b in son if b['isim'] == 'Ev Corbasi']
        self.assertEqual(len(customlar), 1)
        self.assertEqual(customlar[0]['miktar'], 2.0)
        self.assertEqual(customlar[0]['kalori'], 240)
        self.assertFalse(customlar[0]['verified'])

    def test_ogun_ekle_verified_makro_sunucuda(self):
        resp = self.client.post(reverse('ogun_ekle'), {
            'tarih': self.bugun, 'ogun_tipi': 'sabah',
            'besin_id': self.besin.id, 'miktar': '200',
        })
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        # 200g tavuk -> 200 kcal, 40 protein, 10 yag
        self.assertEqual(data['toplam']['kalori'], 200)
        self.assertEqual(data['toplam']['protein'], 40.0)
        self.assertEqual(data['toplam']['yag'], 10.0)
        self.assertEqual(len(data['ogunler']['sabah']), 1)

    def test_ogun_ekle_gecersiz_ogun_tipi(self):
        resp = self.client.post(reverse('ogun_ekle'), {
            'tarih': self.bugun, 'ogun_tipi': 'gece', 'besin_id': self.besin.id, 'miktar': '100',
        })
        self.assertEqual(resp.status_code, 400)

    def test_ogun_ekle_nan_miktar_400_degil_500(self):
        # miktar='nan' eskiden Decimal('NaN') <= 0 ile InvalidOperation -> 500'e
        # dusuyordu; artik temiz 400 donmeli.
        for kotu in ('nan', 'inf', 'Infinity'):
            resp = self.client.post(reverse('ogun_ekle'), {
                'tarih': self.bugun, 'ogun_tipi': 'sabah',
                'besin_id': self.besin.id, 'miktar': kotu,
            })
            self.assertEqual(resp.status_code, 400, kotu)
            self.assertIn('error', resp.json())

    def test_ogun_ekle_gelecek_tarih_reddedilir(self):
        yarin = (timezone.localdate() + timedelta(days=1)).strftime('%Y-%m-%d')
        resp = self.client.post(reverse('ogun_ekle'), {
            'tarih': yarin, 'ogun_tipi': 'sabah', 'besin_id': self.besin.id, 'miktar': '100',
        })
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(OgunKaydi.objects.filter(user=self.user).exists())

    def test_ogun_sil_toplami_gunceller(self):
        self.client.post(reverse('ogun_ekle'), {
            'tarih': self.bugun, 'ogun_tipi': 'sabah', 'besin_id': self.besin.id, 'miktar': '100',
        })
        kayit = OgunKaydi.objects.get(user=self.user)
        resp = self.client.post(reverse('ogun_sil', args=[kayit.id]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['toplam']['kalori'], 0)

    def test_ogun_guncelle_makro_yeniden_hesap(self):
        self.client.post(reverse('ogun_ekle'), {
            'tarih': self.bugun, 'ogun_tipi': 'sabah', 'besin_id': self.besin.id, 'miktar': '100',
        })
        kayit = OgunKaydi.objects.get(user=self.user)
        resp = self.client.post(reverse('ogun_guncelle', args=[kayit.id]), {'miktar': '250'})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['toplam']['kalori'], 250)  # 250g * 100/100

    def test_ogunleri_kopyala_onceki_gunu_bos_gune_kopyalar(self):
        dun = timezone.localdate() - timedelta(days=1)
        self.client.post(reverse('ogun_ekle'), {
            'tarih': dun.strftime('%Y-%m-%d'), 'ogun_tipi': 'sabah',
            'besin_id': self.besin.id, 'miktar': '150',
        })
        gun_resp = self.client.get(reverse('beslenme_gun'), {'tarih': self.bugun})
        self.assertEqual(gun_resp.json()['onceki_gun_ogun_sayisi'], 1)
        resp = self.client.post(reverse('ogunleri_kopyala'), {'tarih': self.bugun})
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertEqual(data['kopyalanan'], 1)
        self.assertEqual(data['onceki_gun_ogun_sayisi'], 1)
        self.assertEqual(data['toplam']['kalori'], 150)
        self.assertEqual(len(data['ogunler']['sabah']), 1)
        self.assertEqual(OgunKaydi.objects.filter(user=self.user, tarih=timezone.localdate()).count(), 1)

    def test_beslenme_gun_onceki_gun_sayisi_yoksa_sifir_doner(self):
        resp = self.client.get(reverse('beslenme_gun'), {'tarih': self.bugun})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['onceki_gun_ogun_sayisi'], 0)

    def test_ogunleri_kopyala_hedef_doluysa_cift_kayit_uretmez(self):
        dun = timezone.localdate() - timedelta(days=1)
        for tarih in [dun.strftime('%Y-%m-%d'), self.bugun]:
            self.client.post(reverse('ogun_ekle'), {
                'tarih': tarih, 'ogun_tipi': 'sabah',
                'besin_id': self.besin.id, 'miktar': '100',
            })
        resp = self.client.post(reverse('ogunleri_kopyala'), {'tarih': self.bugun})
        self.assertEqual(resp.status_code, 400)
        self.assertIn('zaten ogun kaydi', resp.json()['error'])
        self.assertEqual(OgunKaydi.objects.filter(user=self.user, tarih=timezone.localdate()).count(), 1)

    def test_su_ekle_ve_clamp(self):
        resp = self.client.post(reverse('su_ekle'), {'tarih': self.bugun, 'ml': '500'})
        self.assertEqual(resp.json()['su_ml'], 500)
        # Negatif clamp 0'in altina inmez
        resp = self.client.post(reverse('su_ekle'), {'tarih': self.bugun, 'ml': '-9999'})
        self.assertEqual(resp.json()['su_ml'], 0)

    def test_su_ekle_gelecek_tarih_reddedilir(self):
        yarin = (timezone.localdate() + timedelta(days=1)).strftime('%Y-%m-%d')
        resp = self.client.post(reverse('su_ekle'), {'tarih': yarin, 'ml': '500'})
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(
            GunlukBeslenmeSu.objects.filter(user=self.user, tarih__gt=timezone.localdate()).exists()
        )

    def test_idor_baskasinin_kaydini_silemez(self):
        self.client.post(reverse('ogun_ekle'), {
            'tarih': self.bugun, 'ogun_tipi': 'sabah', 'besin_id': self.besin.id, 'miktar': '100',
        })
        kayit = OgunKaydi.objects.get(user=self.user)
        # Baska kullanici
        diger = User.objects.create_user('mehmet', 'm@test.com', 'sifre1234')
        diger.profil.is_onboarded = True
        diger.profil.save(update_fields=['is_onboarded'])
        self.client.logout()
        self.client.force_login(diger)
        resp = self.client.post(reverse('ogun_sil', args=[kayit.id]))
        self.assertEqual(resp.status_code, 404)
        self.assertTrue(OgunKaydi.objects.filter(id=kayit.id).exists())

    def test_besin_ara(self):
        resp = self.client.get(reverse('besin_ara'), {'q': 'Test Tavuk'})
        self.assertEqual(resp.status_code, 200)
        isimler = [s['isim'] for s in resp.json()['sonuclar']]
        self.assertIn('Test Tavuk', isimler)

    def test_besin_ara_api_ile_ayni_alanlarda_arar(self):
        sorgular = ['Test Chicken', 'Fit Marka', 'TEST-BARKOD-001', 'test-source-tavuk']
        for sorgu in sorgular:
            with self.subTest(sorgu=sorgu):
                resp = self.client.get(reverse('besin_ara'), {'q': sorgu})
                self.assertEqual(resp.status_code, 200)
                self.assertIn('Test Tavuk', [s['isim'] for s in resp.json()['sonuclar']])

    def test_besin_ara_rejected_kayitlari_gizler(self):
        Besin.objects.create(
            isim='Reddedilen Tavuk',
            isim_ingilizce='Rejected Chicken',
            marka='Fit Marka',
            barkod='TEST-BARKOD-REJECTED',
            kaynak_id='test-source-rejected',
            kalori_100g=90,
            protein_100g=Decimal('18.0'),
            karbonhidrat_100g=Decimal('1.0'),
            yag_100g=Decimal('2.0'),
            quality_status='rejected',
        )

        resp = self.client.get(reverse('besin_ara'), {'q': 'Reddedilen Tavuk'})

        self.assertEqual(resp.status_code, 200)
        self.assertNotIn('Reddedilen Tavuk', [s['isim'] for s in resp.json()['sonuclar']])

    def test_besin_ara_alias_ve_arama_logu_kullanir(self):
        BesinAlias.objects.create(besin=self.besin, isim='Proteinli tavuk gogsu')

        resp = self.client.get(reverse('besin_ara'), {'q': 'gogsu'})

        self.assertEqual(resp.status_code, 200)
        sonuc = resp.json()['sonuclar'][0]
        self.assertEqual(sonuc['isim'], 'Test Tavuk')
        self.assertIn('Proteinli tavuk gogsu', sonuc['aliases'])
        log = BesinAramaLog.objects.latest('id')
        self.assertEqual(log.query, 'gogsu')
        self.assertEqual(log.result_count, 1)
        self.assertEqual(log.top_result, self.besin)

    def test_besin_ara_porsiyon_metadata_dondurur(self):
        BesinPorsiyon.objects.create(
            besin=self.besin,
            isim='Porsiyon',
            gram_esdegeri=Decimal('120.0'),
            varsayilan=True,
            sira=10,
        )

        resp = self.client.get(reverse('besin_ara'), {'q': 'Test Tavuk'})

        portion = resp.json()['sonuclar'][0]['porsiyonlar'][0]
        self.assertEqual(portion['isim'], 'Porsiyon')
        self.assertTrue(portion['varsayilan'])
        self.assertEqual(portion['sira'], 10)

    def test_besin_ara_kisa_sorgu_bos(self):
        resp = self.client.get(reverse('besin_ara'), {'q': 'a'})
        self.assertEqual(resp.json()['sonuclar'], [])

    def test_seed_migration_besinleri_yuklendi(self):
        # 0028 migration en az birkac yuz jenerik besin yuklemeli.
        self.assertGreater(Besin.objects.count(), 100)


class BeslenmeSeedTests(TestCase):
    def test_genis_besin_seed_calisti(self):
        # Bilinen jenerik bir besin (0019 seed) hala mevcut olmali.
        self.assertTrue(Besin.objects.filter(isim__icontains='Yumurta').exists())


class BesinAramaLogBirlestirmeTests(TestCase):
    """Canli aramanin tus-vurusu gurultusunu tek kayda toplamasi.

    Prod olcumu: 169 benzersiz sorgunun 100'u (%59) baska bir sorgunun onekiydi
    ("ba" -> "bah" -> "bahs" -> "bahs p"). aggregate_arama_ihtiyaclari bu
    gurultunun uzerinde calistigi icin "kullanici neyi bulamiyor" sinyali
    kullanilamaz haldeydi.
    """

    def setUp(self):
        self.user = User.objects.create_user('mert', 'mert@test.com', 'sifre1234')
        self.user.profil.is_onboarded = True
        self.user.profil.save(update_fields=['is_onboarded'])
        self.client.force_login(self.user)

    def _ara(self, q):
        return self.client.get(reverse('besin_ara'), {'q': q})

    def test_yazim_dizisi_tek_kayitta_toplanir(self):
        for adim in ('ba', 'bah', 'bahs', 'bahs p'):
            self._ara(adim)

        loglar = BesinAramaLog.objects.filter(user=self.user)
        self.assertEqual(loglar.count(), 1, 'yazim dizisi tek kayit olmali')
        # Kayit, kullanicinin YERLESTIGI son sorguyu tasimali.
        self.assertEqual(loglar.first().query, 'bahs p')

    def test_geri_silme_de_ayni_kayda_yazilir(self):
        self._ara('mercimek')
        self._ara('mercim')

        loglar = BesinAramaLog.objects.filter(user=self.user)
        self.assertEqual(loglar.count(), 1)
        self.assertEqual(loglar.first().query, 'mercim')

    def test_farkli_arama_yeni_kayit_acar(self):
        self._ara('tavuk')
        self._ara('yumurta')

        self.assertEqual(BesinAramaLog.objects.filter(user=self.user).count(), 2)

    def test_pencere_disindaki_tekrar_yeni_kayit_acar(self):
        self._ara('tavuk')
        eski = BesinAramaLog.objects.get(user=self.user)
        eski.created_at = timezone.now() - timedelta(minutes=5)
        eski.save(update_fields=['created_at'])

        self._ara('tavuk suyu')

        self.assertEqual(BesinAramaLog.objects.filter(user=self.user).count(), 2)

    def test_baska_kullanicinin_kaydi_birlestirilmez(self):
        self._ara('tavuk')

        baskasi = User.objects.create_user('zeynep', 'zeynep@test.com', 'sifre1234')
        baskasi.profil.is_onboarded = True
        baskasi.profil.save(update_fields=['is_onboarded'])
        self.client.force_login(baskasi)
        self._ara('tavuk go')

        self.assertEqual(BesinAramaLog.objects.filter(user=self.user).count(), 1)
        self.assertEqual(BesinAramaLog.objects.filter(user=baskasi).count(), 1)

    def test_sonuc_sayisi_son_adimla_guncellenir(self):
        Besin.objects.create(
            isim='Tavuk Gogsu', kaynak_id='test-tavuk-gogsu', kalori_100g=165,
            protein_100g=Decimal('31.0'), karbonhidrat_100g=Decimal('0.0'),
            yag_100g=Decimal('3.6'),
        )
        self._ara('ta')
        self._ara('tavuk gogsu')

        log = BesinAramaLog.objects.get(user=self.user)
        self.assertEqual(log.query, 'tavuk gogsu')
        self.assertGreaterEqual(log.result_count, 1)


class CollapseAramaLoglariTests(TestCase):
    """Gecmis loglarin geriye donuk toplanmasi (collapse_arama_loglari)."""

    def setUp(self):
        self.user = User.objects.create_user('deniz', 'deniz@test.com', 'sifre1234')
        self.baslangic = timezone.now() - timedelta(hours=1)

    def _log(self, query, saniye, user=None, source='web'):
        log = BesinAramaLog.objects.create(
            user=user or self.user, query=query, result_count=0, source=source,
        )
        BesinAramaLog.objects.filter(pk=log.pk).update(
            created_at=self.baslangic + timedelta(seconds=saniye)
        )
        return log

    def _calistir(self, **kwargs):
        from django.core.management import call_command
        from io import StringIO
        out = StringIO()
        call_command('collapse_arama_loglari', stdout=out, **kwargs)
        return out.getvalue()

    def test_yazim_dizisi_son_kayda_toplanir(self):
        for i, q in enumerate(('ba', 'bah', 'bahs', 'bahs p')):
            self._log(q, i * 2)

        self._calistir()

        kalan = BesinAramaLog.objects.all()
        self.assertEqual(kalan.count(), 1)
        self.assertEqual(kalan.first().query, 'bahs p')

    def test_dry_run_silmez(self):
        for i, q in enumerate(('ta', 'tav', 'tavuk')):
            self._log(q, i * 2)

        cikti = self._calistir(dry_run=True)

        self.assertEqual(BesinAramaLog.objects.count(), 3)
        self.assertIn('silinen 2', cikti)

    def test_pencere_disi_ayri_kalir(self):
        self._log('tavuk', 0)
        self._log('tavuk suyu', 600)  # 10 dk sonra -> ayri arama

        self._calistir()

        self.assertEqual(BesinAramaLog.objects.count(), 2)

    def test_ilgisiz_sorgular_korunur(self):
        self._log('tavuk', 0)
        self._log('yumurta', 2)
        self._log('mercimek', 4)

        self._calistir()

        self.assertEqual(BesinAramaLog.objects.count(), 3)

    def test_kullanicilar_birbirine_karismaz(self):
        digeri = User.objects.create_user('ece', 'ece@test.com', 'sifre1234')
        self._log('tav', 0)
        self._log('tavuk', 2, user=digeri)

        self._calistir()

        self.assertEqual(BesinAramaLog.objects.filter(user=self.user).count(), 1)
        self.assertEqual(BesinAramaLog.objects.filter(user=digeri).count(), 1)

    def test_kullanicisiz_kayitlara_dokunulmaz(self):
        BesinAramaLog.objects.create(user=None, query='ano', result_count=0, source='web')
        BesinAramaLog.objects.create(user=None, query='anonim', result_count=0, source='web')

        self._calistir()

        self.assertEqual(BesinAramaLog.objects.filter(user__isnull=True).count(), 2)

    def test_geri_silme_de_toplanir(self):
        self._log('mercimek', 0)
        self._log('mercim', 2)

        self._calistir()

        kalan = BesinAramaLog.objects.all()
        self.assertEqual(kalan.count(), 1)
        self.assertEqual(kalan.first().query, 'mercim')


class OgunGramSiniriTests(TestCase):
    """Tek kayitta izin verilen agirlik GRAM uzerinden dogrulanmali (R-24).

    Eski kod yalniz `miktar` sayisina bakiyordu ve porsiyonun kac gram ettigini
    hesaba katmiyordu. Uretim verisinde su kayit vardi:

        BolBol Hamburger Sos · 1000 "Yemek Kasigi" · 15 kg · 59.700 kcal

    Sayi (1000) tavanin (10000) altinda oldugu icin gecmisti. Asagidaki testler
    kontrolun carpimdan SONRA yapildigini kilitler.
    """

    def setUp(self):
        self.user = User.objects.create_user('gramci', 'gram@test.com', 'sifre1234')
        self.user.profil.is_onboarded = True
        self.user.profil.save(update_fields=['is_onboarded'])
        self.client.force_login(self.user)
        self.bugun = timezone.localdate().strftime('%Y-%m-%d')

        self.sos = Besin.objects.create(
            isim='Test Hamburger Sos', kaynak_id='test-sos',
            kalori_100g=398, protein_100g=Decimal('1.1'),
            karbonhidrat_100g=Decimal('10.0'), yag_100g=Decimal('36.4'),
        )
        # 15 g'lik kasik: 1000 adet = 15 kg -> reddedilmeli.
        self.kasik = BesinPorsiyon.objects.create(
            besin=self.sos, isim='Yemek Kaşığı', gram_esdegeri=Decimal('15.0'), sira=1,
        )
        self.pastirma = Besin.objects.create(
            isim='Test Pastırma', kaynak_id='test-pastirma',
            kalori_100g=250, protein_100g=Decimal('30.0'),
            karbonhidrat_100g=Decimal('1.0'), yag_100g=Decimal('14.0'),
        )
        # 5 g'lik ince dilim: 122 adet = 610 g -> KABUL EDILMELI.
        self.dilim = BesinPorsiyon.objects.create(
            besin=self.pastirma, isim='Adet', gram_esdegeri=Decimal('5.0'), sira=1,
        )
        self.icecek = Besin.objects.create(
            isim='Test Gazoz 2.5 L', kaynak_id='test-gazoz',
            kalori_100g=24, protein_100g=Decimal('0.0'),
            karbonhidrat_100g=Decimal('6.0'), yag_100g=Decimal('0.0'),
        )
        # 2500 g'lik paket: 1 adet = 2.5 kg -> KABUL EDILMELI.
        self.paket = BesinPorsiyon.objects.create(
            besin=self.icecek, isim='Paket (2500 g)', gram_esdegeri=Decimal('2500.0'), sira=1,
        )

    def _ekle(self, besin, miktar, porsiyon=None):
        veri = {
            'tarih': self.bugun, 'ogun_tipi': 'sabah',
            'besin_id': besin.id, 'miktar': str(miktar),
        }
        if porsiyon is not None:
            veri['porsiyon_id'] = porsiyon.id
        return self.client.post(reverse('ogun_ekle'), veri)

    def test_porsiyon_carpimi_gram_tavanini_asarsa_reddedilir(self):
        """Uretimdeki gercek hatali kayit: 1000 x 15 g = 15 kg."""
        resp = self._ekle(self.sos, 1000, self.kasik)

        self.assertEqual(resp.status_code, 400)
        self.assertIn('5 kg', resp.json()['error'])
        self.assertEqual(OgunKaydi.objects.count(), 0)

    def test_yuksek_adet_ama_dusuk_gram_kabul_edilir(self):
        """122 dilim pastirma = 610 g. Adet yuksek ama agirlik normal.

        Bu test bilerek var: 'porsiyon basina en fazla N adet' seklinde bir
        tavan konulsaydi bu mesru giris haksiz yere reddedilirdi. Anlamli
        olcut adet degil, gram.
        """
        resp = self._ekle(self.pastirma, 122, self.dilim)

        self.assertEqual(resp.status_code, 201)
        kayit = OgunKaydi.objects.get()
        self.assertEqual(kayit.miktar, Decimal('122.0'))
        self.assertEqual(kayit.miktar_birimi, 'Adet')
        # 610 g x 250 kcal/100g
        self.assertEqual(kayit.kalori, 1525)

    def test_tek_buyuk_porsiyon_kabul_edilir(self):
        """2.5 L'lik icecek paketi mesru bir giris; 5 kg tavani engellememeli."""
        resp = self._ekle(self.icecek, 1, self.paket)

        self.assertEqual(resp.status_code, 201)
        self.assertEqual(OgunKaydi.objects.get().miktar_birimi, 'Paket (2500 g)')

    def test_tavan_tam_sinirda_kabul_edilir(self):
        """2 x 2500 g = 5000 g tam tavanda; reddedilmemeli."""
        resp = self._ekle(self.icecek, 2, self.paket)

        self.assertEqual(resp.status_code, 201)

    def test_tavanin_bir_tik_ustu_reddedilir(self):
        """3 x 2500 g = 7500 g."""
        resp = self._ekle(self.icecek, 3, self.paket)

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(OgunKaydi.objects.count(), 0)

    def test_gram_girisinde_de_tavan_gecerli(self):
        resp = self._ekle(self.sos, 6000)

        self.assertEqual(resp.status_code, 400)
        self.assertIn('5 kg', resp.json()['error'])

    def test_ozel_besinde_de_tavan_gecerli(self):
        resp = self.client.post(reverse('ogun_ekle'), {
            'tarih': self.bugun, 'ogun_tipi': 'sabah',
            'besin_isim': 'Elde yazilan yemek', 'miktar': '6000',
            'kalori': '500', 'protein': '10', 'karbonhidrat': '20', 'yag': '5',
        })

        self.assertEqual(resp.status_code, 400)
        self.assertIn('5 kg', resp.json()['error'])

    def test_ozel_besinde_asiri_makro_sessizce_kirpilmaz(self):
        """Eskiden _clamp_makro sessizce 9999.9 yapiyordu; artik hata donmeli."""
        resp = self.client.post(reverse('ogun_ekle'), {
            'tarih': self.bugun, 'ogun_tipi': 'sabah',
            'besin_isim': 'Sacma makro', 'miktar': '100',
            'kalori': '500', 'protein': '50000', 'karbonhidrat': '0', 'yag': '0',
        })

        self.assertEqual(resp.status_code, 400)
        self.assertIn('Protein', resp.json()['error'])
        self.assertEqual(OgunKaydi.objects.count(), 0)

    def test_guncellemede_de_tavan_gecerli(self):
        """Once gecerli kayit, sonra tavanin ustune cikaran duzenleme."""
        self._ekle(self.icecek, 1, self.paket)
        kayit = OgunKaydi.objects.get()

        resp = self.client.post(reverse('ogun_guncelle', args=[kayit.id]), {'miktar': '4'})

        self.assertEqual(resp.status_code, 400)
        kayit.refresh_from_db()
        self.assertEqual(kayit.miktar, Decimal('1.0'))

    def test_mevcut_hatali_kayit_kucultulerek_duzeltilebilir(self):
        """Tavani asan eski kayitlar kilitlenmemeli — kucultmeye izin var."""
        kayit = OgunKaydi.objects.create(
            user=self.user, tarih=timezone.localdate(), ogun_tipi='sabah',
            besin=self.sos, porsiyon=self.kasik, besin_isim=self.sos.isim,
            miktar=Decimal('1000.0'), miktar_birimi='Yemek Kaşığı',
            kalori=59700, protein=Decimal('165.0'),
            karbonhidrat=Decimal('1500.0'), yag=Decimal('5460.0'),
        )

        resp = self.client.post(reverse('ogun_guncelle', args=[kayit.id]), {'miktar': '2'})

        self.assertEqual(resp.status_code, 200)
        kayit.refresh_from_db()
        self.assertEqual(kayit.miktar, Decimal('2.0'))
        self.assertEqual(kayit.kalori, 119)  # 30 g x 398 kcal/100g


class BeslenmeGosterimTests(TestCase):
    """Liste satiri miktari KENDI birimiyle yazmali.

    Sablon eskiden birimi sabit ' g' basiyordu: kullanici "Dilim" secse bile
    listede "4 g" goruyordu. Birim sunucudan zaten geliyordu (`miktar_birimi`),
    yalnizca kullanilmiyordu. Mobil ayni yerde dogru davraniyordu
    (ogun_bolumu_karti.dart), yani sapma web'e ozeldi.
    """

    def setUp(self):
        self.user = User.objects.create_user('gosterim', 'g@test.com', 'sifre1234')
        self.user.profil.is_onboarded = True
        self.user.profil.save(update_fields=['is_onboarded'])
        self.client.force_login(self.user)

    def test_sablon_birimi_sabit_g_olarak_basmaz(self):
        resp = self.client.get(reverse('beslenme'))

        self.assertContains(resp, 'function formatMiktarBirim')
        self.assertContains(resp, 'k.miktar_birimi')
        # Regresyon: eski sabit birim kalibi geri gelmemeli.
        self.assertNotContains(resp, "formatMiktar(k.miktar) + ' g")

    def test_sablon_makrolari_okunur_bicimde_yazar(self):
        resp = self.client.get(reverse('beslenme'))

        self.assertContains(resp, 'function formatMakro')
        # Regresyon: bitisik "P12 K30 Y5" kalibi geri gelmemeli.
        self.assertNotContains(resp, "' K' + Math.round")
        self.assertNotContains(resp, "' Y' + Math.round")

    def test_kayit_json_birimi_iceriyor(self):
        """Sablonun kullanabilmesi icin birim payload'da olmali."""
        besin = Besin.objects.create(
            isim='Test Ekmek', kaynak_id='test-ekmek', kalori_100g=265,
            protein_100g=Decimal('9.0'), karbonhidrat_100g=Decimal('49.0'),
            yag_100g=Decimal('3.2'),
        )
        porsiyon = BesinPorsiyon.objects.create(
            besin=besin, isim='Dilim', gram_esdegeri=Decimal('25.0'), sira=1,
        )
        self.client.post(reverse('ogun_ekle'), {
            'tarih': timezone.localdate().strftime('%Y-%m-%d'), 'ogun_tipi': 'sabah',
            'besin_id': besin.id, 'porsiyon_id': porsiyon.id, 'miktar': '4',
        })

        resp = self.client.get(reverse('beslenme_gun'))
        kayit = resp.json()['ogunler']['sabah'][0]

        self.assertEqual(kayit['miktar_birimi'], 'Dilim')
        self.assertEqual(kayit['miktar'], 4.0)
        self.assertEqual(kayit['kalori'], 265)  # 100 g
