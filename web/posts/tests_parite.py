"""WEB <-> API parite nobetcileri.

Bu dosya, `fitrehber-api` deposundaki `api` uygulamasiyla AYNI kalmasi gereken
davranislari kilitler. Iki depo ayri deploy edilir ve birbirinin kodunu import
etmez; o yuzden parite "paylasilan kod" ile degil, iki tarafta da ayni olan
ALTIN VEKTORLER ile korunur.

Bir taraf degistirilip digeri unutulursa, degistirilen tarafin CI'i kirmizi
yanar. Gecmiste tam olarak bu oldu ve aylarca fark edilmedi: buradaki
`normalize_food_text`e NFKD adimi eklendi, API'ye eklenmedi; 9.110 alias'in
373'u iki tarafta farkli anahtar uretmeye basladi. Hata mesaji yoktu, log
yoktu — yalniz arama sonucu bostu.

API tarafindaki esi: fitrehber-api/api/tests.py
  - NormalizeParityTests
  - AramaParityTests
ALTIN VEKTORLER IKI DOSYADA DA BIREBIR AYNI OLMALI.
"""
import inspect
from decimal import Decimal

from django.db.models import NOT_PROVIDED
from django.test import SimpleTestCase

from . import beslenme_views
from .besin_quality import normalize_food_text


class NormalizeParityTests(SimpleTestCase):
    """`normalize_food_text`, API'nin `_normalize_food_text`'i ile ayni olmali.

    Bu fonksiyonun ciktisi `posts_besinalias.normalized` sutununa YAZILIR ve
    ayni sutunda hem WEB hem API arama yapar. Iki fonksiyon ayrisirsa arama
    sessizce bos doner.
    """

    # (girdi, beklenen cikti) — fitrehber-api/api/tests.py ile ayni liste.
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
        for girdi, beklenen in self.ALTIN_VEKTORLER:
            with self.subTest(girdi=girdi):
                self.assertEqual(normalize_food_text(girdi), beklenen)

    def test_buyuk_i_gorunmez_nokta_birakmaz(self):
        """'İ'.casefold() -> 'i' + U+0307. NFKD adimi bu noktayi temizler.

        Bu tek satir API tarafinda eksikti ve hicbir test kirilmiyordu; hata
        yalniz uretimde, Turkce marka isimlerinde ortaya cikiyordu.
        """
        sonuc = normalize_food_text('İÇİM')

        self.assertEqual(sonuc, 'icim')
        self.assertNotIn('̇', sonuc)

    def test_metin_olmayan_girdi_patlatmaz(self):
        """Iki taraf da `str(value or '')` kullanir; falsy girdi bos string olur.

        `0 -> ''` bir tuhaflik (str(0) beklenebilirdi) ama besin isminde 0
        gecmedigi icin zararsiz. Onemli olan IKI TARAFIN AYNI tuhafligi
        paylasmasi — biri duzeltilirse burasi kirilir.
        """
        self.assertEqual(normalize_food_text(None), '')
        self.assertEqual(normalize_food_text(0), '')
        self.assertEqual(normalize_food_text(False), '')
        self.assertEqual(normalize_food_text(12), '12')
        self.assertEqual(normalize_food_text('0'), '0')


class AramaParityTests(SimpleTestCase):
    """Besin aramasinin siralamasi ve miktar siniri API ile ayni olmali."""

    # fitrehber-api/api/views.BesinArama.get_queryset ile birebir ayni olmali.
    BEKLENEN_SIRALAMA = ('search_rank', '-is_verified', '-quality_score', 'isim')

    # fitrehber-api/api/views._MAX_MIKTAR ile ayni olmali.
    BEKLENEN_MAX_MIKTAR = Decimal('10000')

    def test_siralama_api_ile_ayni(self):
        kaynak = inspect.getsource(beslenme_views.besin_ara)
        beklenen_satir = '.order_by({})'.format(
            ', '.join(repr(alan) for alan in self.BEKLENEN_SIRALAMA)
        )

        self.assertIn(
            beklenen_satir,
            kaynak.replace('"', "'"),
            msg=(
                'Besin arama siralamasi API ile ayrildi. API tarafi: '
                'fitrehber-api/api/views.py::BesinArama.get_queryset'
            ),
        )

    def test_max_miktar_api_ile_ayni(self):
        self.assertEqual(beslenme_views._MAX_MIKTAR, self.BEKLENEN_MAX_MIKTAR)


class MirrorSemaParityTests(SimpleTestCase):
    """API'nin mirror'ladigi sutunlar WEB'de hala duruyor mu?

    Bu test tek yonlu: WEB bu tablolara yeni sutun eklerse SUSAR (mirror onu
    gormek zorunda degil). Ama mirror'in dayandigi bir sutun kaldirilir ya da
    yeniden adlandirilirsa KIRILIR — cunku o an API uretimde 500 dondurmeye
    baslar ve bunu haber verecek baska hicbir sey yoktur.

    API tarafindaki esi: fitrehber-api/api/tests.py::MirrorSemaParityTests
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

    def test_mirror_dayandigi_sutunlar_hala_var(self):
        from django.apps import apps

        # include_auto_created: `begenenler` / `kaydedenler` gibi M2M ara
        # tablolari WEB'de ManyToManyField'dan otomatik uretilir, bagimsiz
        # model olarak gorunmez. API tarafi onlari acik model olarak yazmak
        # ZORUNDA (managed=False ile sorgulayabilmek icin), o yuzden bu
        # karsilastirmada da gorunur olmalari gerekiyor.
        gercek = {
            model._meta.db_table: {
                alan.column for alan in model._meta.concrete_fields
            }
            for model in apps.get_app_config('posts').get_models(
                include_auto_created=True
            )
        }

        for tablo, gerekli in self.MIRROR_SUTUNLARI.items():
            with self.subTest(tablo=tablo):
                self.assertIn(
                    tablo,
                    gercek,
                    msg=(
                        f'{tablo} tablosu WEB modellerinde yok. API bu tabloyu '
                        'mirror'"'"'liyor — kaldirildiysa API de guncellenmeli.'
                    ),
                )
                eksik = set(gerekli) - gercek[tablo]
                self.assertEqual(
                    eksik,
                    set(),
                    msg=(
                        f'{tablo} tablosundan API mirror'"'"'inin dayandigi sutun(lar) '
                        f'kaldirildi: {sorted(eksik)}. fitrehber-api/api/models.py '
                        'da guncellenmeli, yoksa API uretimde 500 doner.'
                    ),
                )

    def test_not_null_sutunlar_api_mirrorinda_tanimli(self):
        """NOT NULL + defaultsiz sutunlar API mirror'inda OLMALI.

        Bu, ortak veritabani mimarisinin EN KRITIK riskidir:

        API ayni tablolara INSERT yapar (ogun kaydi, yorum, profil, aktivite).
        MySQL strict mode'da (varsayilan) bir sutun NOT NULL ise ve hem Python
        hem DB varsayilani yoksa, API o sutunu yazamadigi icin INSERT 500 ile
        basarisiz olur.

        Yani: WEB'e "NOT NULL, default'suz" bir sutun eklenirse ve API
        mirror'i guncellenmezse — hicbir test bunu yakalamazdi. Bu test
        yakalar.

        Kural: bir sutunun NOT NULL olmasi ve varsayilani olmamasi halinde
        API mirror'inda tanimli olmasi gerekir. (nullable sutunlar sorun
        degildir: API onlari yazmaz, sorun olmaz.)
        """
        from django.apps import apps

        modeller = {
            model._meta.db_table: model
            for model in apps.get_app_config('posts').get_models(
                include_auto_created=True
            )
        }

        for tablo, gerekli in self.MIRROR_SUTUNLARI.items():
            model = modeller.get(tablo)
            if model is None:
                continue
            with self.subTest(tablo=tablo):
                zorunlu = set()
                for alan in model._meta.concrete_fields:
                    if alan.primary_key:
                        continue
                    if alan.null:
                        continue
                    # auto_now / auto_now_add yalnizca tarih alanlarinda vardir.
                    if getattr(alan, 'auto_now', False) or getattr(
                        alan, 'auto_now_add', False
                    ):
                        continue
                    # Django 5.0+ DB varsayilani (Field.db_default). Varsayilan
                    # yoksa deger NOT_PROVIDED sentinel'idir.
                    db_default = getattr(alan, 'db_default', NOT_PROVIDED)
                    if db_default is not NOT_PROVIDED:
                        continue
                    if alan.has_default():
                        continue
                    zorunlu.add(alan.column)

                eksik = zorunlu - set(gerekli)
                self.assertEqual(
                    eksik,
                    set(),
                    msg=(
                        f'{tablo} tablosunda NOT NULL ve varsayilani olmayan '
                        f'sutun(lar) var: {sorted(eksik)}. Bu sutunlar DB '
                        'tarafinda varsayilansiz NOT NULL ise, API INSERT '
                        'yaparken MySQL strict mode\'da 500 doner. Cozum: '
                        'fitrehber-api/api/models.py icindeki ayni modele '
                        'alan ekle (managed=False) ya da WEB tarafinda sutuna '
                        'null=True veya default ver.'
                    ),
                )

    def test_web_only_sutunlar_sadece_nullable(self):
        """WEB'de olup API mirror'inda olmayan sutunlar NULLABLE olmali.

        API bu sutunlari yazmaz, dolayisiyla nullable olmalari sart.
        nullable degillerse yukaridaki test yakalar; bu test ek olarak
        "WEB-only" kolonlari gorunur kilar.
        """
        from django.apps import apps

        modeller = {
            model._meta.db_table: model
            for model in apps.get_app_config('posts').get_models(
                include_auto_created=True
            )
        }

        for tablo, gerekli in self.MIRROR_SUTUNLARI.items():
            model = modeller.get(tablo)
            if model is None:
                continue
            with self.subTest(tablo=tablo):
                sutunlar = {alan.column: alan for alan in model._meta.concrete_fields}
                web_only = set(sutunlar) - set(gerekli)
                for kolon in sorted(web_only):
                    alan = sutunlar[kolon]
                    self.assertTrue(
                        alan.null,
                        msg=(
                            f'{tablo}.{kolon} API mirror\'inda yok ve NOT NULL. '
                            'API bu tabloya INSERT yaptigi icin strict mode\'da '
                            '500 doner.'
                        ),
                    )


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

    def test_gram_tavani_ayni(self):
        self.assertEqual(beslenme_views._MAX_TOPLAM_GRAM, self.BEKLENEN_MAX_TOPLAM_GRAM)

    def test_makro_tavani_ayni(self):
        self.assertEqual(beslenme_views._MAX_MAKRO, self.BEKLENEN_MAX_MAKRO)

    def test_tavan_asma_mesaji_ayni(self):
        self.assertEqual(
            beslenme_views._gram_hatasi(Decimal('5000.1')),
            self.BEKLENEN_MESAJ,
        )

    def test_tavan_altinda_hata_yok(self):
        self.assertIsNone(beslenme_views._gram_hatasi(Decimal('5000')))

    def test_makro_hatasi_ayni_alan_adlarini_kullanir(self):
        asiri = Decimal('10000')
        sifir = Decimal('0')
        self.assertIn('Protein', beslenme_views._makro_hatasi(asiri, sifir, sifir))
        self.assertIn('Karbonhidrat', beslenme_views._makro_hatasi(sifir, asiri, sifir))
        self.assertIn('Yağ', beslenme_views._makro_hatasi(sifir, sifir, asiri))
        self.assertIsNone(beslenme_views._makro_hatasi(sifir, sifir, sifir))


class CacheParityTests(SimpleTestCase):
    """Cache tablosu iki tarafta AYNI ayarlarla kullanilmali.

    Tablo paylasildigi icin `MAX_ENTRIES` farkli olursa culling taraflardan
    farkli hesaplanir: bir taraf aktif rate-limit sayacini silerken digeri
    silmez. Ayrica tablo adinin ayni olmasi sart (aksi halde API fallback'e
    duser ve throttle sayaaclari worker basina sayilir).
    """

    BEKLENEN_TABLO = 'rate_limit_cache_table'
    BEKLENEN_MAX_ENTRIES = 10000

    def test_cache_tablosu_ayni(self):
        # test_settings.py CACHES'i LocMemCache ile ezer; burada PRODUCTION
        # ayarlarini okumamiz gerekiyor.
        from core import settings as prod_settings

        cache = prod_settings.CACHES['default']
        self.assertEqual(cache['LOCATION'], self.BEKLENEN_TABLO)

    def test_max_entries_degeri_ayni(self):
        from core import settings as prod_settings

        cache = prod_settings.CACHES['default']
        options = cache.get('OPTIONS', {})
        self.assertEqual(
            options.get('MAX_ENTRIES'), self.BEKLENEN_MAX_ENTRIES,
        )


class OnboardingHedefPariteTests(SimpleTestCase):
    """Fitness hedefi listesi ÜÇ tarafta birebir aynı olmalı.

    Neden kritik? API'deki `NutritionCalculator` bu stringler üzerinde
    `contains()` kontrolleriyle TDEE'yi ayarlıyor (`api/serializers.py`).
    Listeler ayrışırsa sadece bir dropdown bozulmaz — KALORİ HESABI sessizce
    bozulur.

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
        from .forms import ONBOARDING_GOAL_CHOICES

        self.assertEqual(tuple(ONBOARDING_GOAL_CHOICES), self.BEKLENEN)

    def test_hedef_listesi_tekrarsiz(self):
        from .forms import ONBOARDING_GOAL_CHOICES

        self.assertEqual(
            len(set(ONBOARDING_GOAL_CHOICES)), len(ONBOARDING_GOAL_CHOICES),
        )

    def test_api_listesiyle_ayni(self):
        """WEB listesi API listesiyle birebir ayni olmali."""
        from .forms import ONBOARDING_GOAL_CHOICES

        api_listesi = (
            'Yağ kaybı',
            'Kas kazanımı',
            'Kondisyon ve genel sağlık',
        )
        self.assertEqual(tuple(ONBOARDING_GOAL_CHOICES), api_listesi)


class SanitizerParityTests(SimpleTestCase):
    """HTML temizleyici iki tarafta BIREBIR ayni davranmali.

    Onceden iki tarafta da farkli durum vardi:
      * WEB: icerik hic temizlenmiyordu ve `mark_safe` ile HAM render
        edildigi icin kayitli kullanici kalici (stored) XSS enjekte
        edebiliyordu.
      * API: YAZMA yolunda temizleme yoktu (okuma yolunda mobil
        normalizer temizliyordu), yani zararli HTML veritabanina
        yazilabiliyordu.

    Artik ikisi de ayni kurallari uyguluyor. ALTIN VEKTORLER
    `fitrehber-api/api/html_sanitizer_fixtures.py` ile birebir ayni olmali.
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

    def test_zarlarsiz_icerik_korunur(self):
        from .html_sanitizer import sanitize_article_html

        icerik = '<p>Merhaba <strong>guzel</strong> dunya</p>'
        self.assertEqual(sanitize_article_html(icerik), icerik)
