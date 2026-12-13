"""Kalori hesaplama araci: formul birim testleri + endpoint testleri."""
from django.test import TestCase
from django.urls import reverse

from . import kalori_hesaplayici as kh


class FormulTests(TestCase):
    def test_bmr_mifflin_erkek(self):
        # 10*80 + 6.25*180 - 5*30 + 5 = 1780
        self.assertEqual(round(kh.bmr_mifflin('E', 80, 180, 30)), 1780)

    def test_bmr_mifflin_kadin(self):
        # 10*60 + 6.25*165 - 5*30 - 161 = 1320.25
        self.assertEqual(round(kh.bmr_mifflin('K', 60, 165, 30)), 1320)

    def test_bmr_mifflin_bilinmeyen_ortalama(self):
        e = kh.bmr_mifflin('E', 70, 170, 30)
        k = kh.bmr_mifflin('K', 70, 170, 30)
        self.assertAlmostEqual(kh.bmr_mifflin('B', 70, 170, 30), (e + k) / 2, places=4)

    def test_tdee_carpanlari(self):
        self.assertEqual(kh.tdee(2000, 'sedanter'), 2400)
        self.assertEqual(kh.tdee(2000, 'orta'), 3100)
        self.assertEqual(kh.tdee(2000, 'cok_aktif'), 3800)

    def test_yag_orani_navy_erkek(self):
        # boy 180, boyun 40, bel 90 -> ~%18.4
        self.assertAlmostEqual(kh.yag_orani_navy('E', 180, 40, 90), 18.4, delta=0.2)

    def test_yag_orani_navy_kadin_kalca_zorunlu(self):
        with self.assertRaises(kh.GirdiHatasi):
            kh.yag_orani_navy('K', 165, 32, 70)  # kalca yok

    def test_yag_orani_navy_bel_boyundan_kucuk_hata(self):
        with self.assertRaises(kh.GirdiHatasi):
            kh.yag_orani_navy('E', 180, 90, 40)  # bel < boyun

    def test_katch_yagsiz_kutleye_dayanir(self):
        # LBM = 80*(1-0.20) = 64; 370 + 21.6*64 = 1752.4
        self.assertAlmostEqual(kh.bmr_katch(80, 20), 1752.4, places=1)

    def test_vki_ve_kategori(self):
        self.assertAlmostEqual(kh.vki(80, 180), 24.69, places=2)
        self.assertEqual(kh.vki_kategori(24.7), 'Normal')
        self.assertEqual(kh.vki_kategori(18.0), 'Zayif')
        self.assertEqual(kh.vki_kategori(32), 'Obez (1. Derece)')

    def test_makrolar_dengeli_toplam(self):
        m = kh.makrolar(2000, 'dengeli')
        self.assertEqual(m['protein'], 150)      # 2000*0.30/4
        self.assertEqual(m['karbonhidrat'], 225)  # 2000*0.45/4
        self.assertEqual(m['yag'], 56)            # 2000*0.25/9 -> 55.6

    def test_hedef_tablosu_koru_ve_acik(self):
        satirlar = kh.hedef_tablosu(2759, 'E')
        koru = next(s for s in satirlar if s['anahtar'] == 'koru')
        ver = next(s for s in satirlar if s['anahtar'] == 'ver')
        self.assertEqual(koru['kalori'], 2759)
        self.assertEqual(ver['kalori'], 2259)  # 2759 - 500

    def test_hedef_tablosu_saglikli_tabana_clamp(self):
        # Dusuk TDEE'de asiri acik tabana (K=1200) cekilir.
        satirlar = kh.hedef_tablosu(1142, 'K')
        hizli = next(s for s in satirlar if s['anahtar'] == 'hizli_ver')
        self.assertEqual(hizli['kalori'], 1200)  # max(1142-750, 1200)

    def test_hesapla_basit_anahtarlar(self):
        r = kh.hesapla('basit', cinsiyet='E', yas=30, boy=180, kilo=80, aktivite='orta')
        self.assertEqual(r['mod'], 'basit')
        self.assertEqual(r['bmr'], 1780)
        self.assertEqual(r['tdee'], 2759)
        self.assertEqual(r['bmr_yontem'], 'Mifflin-St Jeor')
        self.assertEqual(r['yag_orani_yontem'], 'BMI (Deurenberg)')
        self.assertEqual(len(r['hedefler']), 6)
        # Varsayilan secili hedef = Koru (TDEE); her hedef tum makro presetlerini tasir.
        self.assertEqual(r['varsayilan_hedef']['anahtar'], 'koru')
        self.assertEqual(r['varsayilan_hedef']['kalori'], 2759)
        self.assertIn('dengeli', r['hedefler'][0]['makro_presetler'])
        self.assertIn('yuksek_protein', r['hedefler'][0]['makro_presetler'])

    def test_hesapla_detayli_navy_ve_katch(self):
        r = kh.hesapla('detayli', cinsiyet='E', yas=30, boy=180, kilo=80,
                       aktivite='orta', boyun=40, bel=90)
        self.assertEqual(r['mod'], 'detayli')
        self.assertEqual(r['bmr_yontem'], 'Katch-McArdle')
        self.assertEqual(r['yag_orani_yontem'], 'US Navy')
        self.assertAlmostEqual(r['yag_orani'], 18.4, delta=0.2)
        self.assertIsNotNone(r['yagsiz_kutle'])
        self.assertIsNotNone(r['yag_kutlesi'])

    def test_hesapla_gecersiz_girdi_hatasi(self):
        with self.assertRaises(kh.GirdiHatasi):
            kh.hesapla('basit', cinsiyet='E', yas='abc', boy=180, kilo=80)
        with self.assertRaises(kh.GirdiHatasi):
            kh.hesapla('basit', cinsiyet='E', yas=30, boy=500, kilo=80)  # boy aralik disi

    def test_hesapla_nan_inf_girdi_hatasi(self):
        # nan/inf float'a donusur ama aralik kiyasini sessizce gecip int(nan) ile
        # patlardi; GirdiHatasi'na cevrilmeli (yoksa view'da 500).
        for kotu in ('nan', 'inf', '-inf', 'NaN', 'Infinity'):
            with self.assertRaises(kh.GirdiHatasi):
                kh.hesapla('basit', cinsiyet='E', yas=kotu, boy=180, kilo=80)


class EndpointTests(TestCase):
    def test_sayfa_acilir_ve_seo_icerir(self):
        resp = self.client.get(reverse('kalori_hesaplama'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Kalori Hesaplama')
        self.assertContains(resp, 'id="khs-form"')
        self.assertContains(resp, '"@type":"FAQPage"')  # FAQ JSON-LD
        self.assertContains(resp, 'Detaylı Hesaplama')

    def test_sayfa_ikincil_anahtar_kelime_icerigi(self):
        # Tek sayfa, ama ilgili sorgular icin de icerik tasir (su/VKI/yag/makro/ideal kilo).
        resp = self.client.get(reverse('kalori_hesaplama'))
        for parca in ['Vücut Kitle İndeksi', 'Su İhtiyacı', 'Makro Hesaplama',
                      'İdeal Kilo', 'Günde ne kadar su içmeliyim']:
            self.assertContains(resp, parca)

    def test_hesapla_endpoint_basit_html_doner(self):
        resp = self.client.post(reverse('kalori_hesapla'), {
            'mod': 'basit', 'cinsiyet': 'E', 'yas': '30', 'boy': '180',
            'kilo': '80', 'aktivite': 'orta',
        })
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['tdee'], 2759)
        self.assertIn('khs-hero-num', data['html'])
        self.assertIn('2759', data['html'])
        self.assertIn('khs-hedef-chip', data['html'])     # tiklanabilir hedef serit
        self.assertIn('khs-makro-tab', data['html'])       # makro preset secici (sonucta)
        self.assertIn('khs-hedefler-data', data['html'])   # client-side veri (sunucuya gitmeden gecis)

    def test_hesapla_endpoint_detayli(self):
        resp = self.client.post(reverse('kalori_hesapla'), {
            'mod': 'detayli', 'cinsiyet': 'E', 'yas': '30', 'boy': '180',
            'kilo': '80', 'aktivite': 'orta', 'boyun': '40', 'bel': '90',
        })
        self.assertEqual(resp.status_code, 200)
        self.assertIn('Yağsız Kütle', resp.json()['html'])

    def test_hesapla_endpoint_gecersiz_400(self):
        resp = self.client.post(reverse('kalori_hesapla'), {
            'mod': 'basit', 'cinsiyet': 'E', 'yas': '', 'boy': '180', 'kilo': '80',
        })
        self.assertEqual(resp.status_code, 400)
        self.assertIn('error', resp.json())

    def test_hesapla_endpoint_nan_400_degil_500(self):
        # yas=nan eskiden int(nan) -> 500'e dusuyordu; artik 400 donmeli.
        resp = self.client.post(reverse('kalori_hesapla'), {
            'mod': 'basit', 'cinsiyet': 'E', 'yas': 'nan', 'boy': '180', 'kilo': '80',
        })
        self.assertEqual(resp.status_code, 400)
        self.assertIn('error', resp.json())

    def test_hesapla_endpoint_get_reddedilir(self):
        self.assertEqual(self.client.get(reverse('kalori_hesapla')).status_code, 405)

    def test_no_js_post_sonucu_render_eder(self):
        resp = self.client.post(reverse('kalori_hesaplama'), {
            'mod': 'basit', 'cinsiyet': 'K', 'yas': '28', 'boy': '165',
            'kilo': '60', 'aktivite': 'hafif',
        })
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'khs-hero-num')  # sonuc parcasi sayfada

    def test_sitemap_kalori_sayfasini_icerir(self):
        resp = self.client.get(reverse('sitemap_xml'))
        self.assertContains(resp, '/kalori-hesaplama/')
