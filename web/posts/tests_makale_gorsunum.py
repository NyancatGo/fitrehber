"""Makale sayfalarinin GORUNUMUNU bozan sanitizer regresyon testleri.

Bu dosya, canlıda tespit edilen bir sinif hatayi kapatir:

Yazar makalesini bir web sayfasinin kopyasi olarak kaydediyor. O sayfanin
HTML'inde semantik tasarim etiketleri ve o sayfaya ait CSS var:

    <header class="hero"> ... <h1>Baslik</h1> ... </header>
    <main class="layout">
      <article class="article-shell">
        <div class="article-body">
          <nav class="box box-toc">...</nav>
          <section class="box box-summary">...</section>

Iki ayri hata vardi:

1. **Yapısal etiketler atiliyordu.** `section`, `article`, `header`, `main`,
   `nav` sanitizer'in allowlist'inde yoktu -> etiket siliniyor, cocuklari
   korunuyordu. Sonuc: yazarin CSS'inin tutunacagi class kancalari
   (`.hero`, `.layout`, `.article-shell`, `.box`) KAYBOLUYORDU. Sayfa "bozuk"
   gorunuyordu: devasa siyah baslik, kaybolan kart zemini, kaybolan h2 vurgusu.

2. **JS'e bagli gizleme kalici gizliyordu.** Yapistirilan sayfanin
   "scroll reveal" CSS'i geliyordu:

       .reveal { opacity: 0; transform: translateY(20px); }
       .reveal.is-visible { opacity: 1; transform: translateY(0); }

   `.is-visible` ekleyen JavaScript ise sanitizer tarafindan ATILIR (XSS
   korumasi). Sonuc: 35 paragraf `opacity: 0` ile kalir ve makale "hic yazi
   gormuyor" gibi gorunur.

Ayrica **parite** onemlidir: sunucuda `bs4` kurulu DEGIL, orada stdlib yolu
calisir; testlerde ise `bs4` kuruludur. Iki yol farkli sonuc verirse hata
sadece production'da gorunur (bu dosya bunu yakaladi). Testler her iki yolu
da ayni girdide karsilastirir.
"""

from django.test import SimpleTestCase, TestCase
from django.contrib.auth.models import User

import re

from posts.html_sanitizer import sanitize_article_html
from posts.html_sanitizer_stdlib import (
    nötrleştir_gizleme,
    sanitize_article_html_stdlib,
)


def _normalize(html):
    """Etiketler arasindaki bosluklari normalize eder.

    bs4 (`html.parser`) ve stdlib (`HTMLParser`) etiketler arasindaki bosluk
    metnini farkli dagitabilir. Bosluk farki kozmetiktir; **yapi** ayni
    olmalidir. Testler bu yuzden normalize edilmis ciktiyi karsilastirir.
    """
    html = re.sub(r'>\s+<', '><', html)
    html = re.sub(r'\s+', ' ', html)
    return html.strip()

# Yapistirilan makale sayfasinin gercek yapisi (kisisaltilmis).
MAKALE_HTML = """
<!doctype html>
<html lang="tr">
<head>
  <meta charset="utf-8">
  <title>Whey Protein</title>
  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter">
  <style>
    .hero { background: linear-gradient(155deg, #060d1f, #122044); color: #fff; }
    .hero h1 { font-size: clamp(2.2rem, 4vw, 4.2rem); margin: 0 0 14px; }
    .article-body h2 { border-left: 4px solid #1d4ed8; padding-left: 14px; }
    .reveal { opacity: 0; transform: translateY(20px); }
    .reveal.is-visible { opacity: 1; transform: translateY(0); }
    * { box-sizing: border-box; }
  </style>
</head>
<body>
  <header class="hero">
    <div class="container hero-inner">
      <span class="badge">Spor Beslenmesi</span>
      <h1>Whey Protein</h1>
      <p class="hero-sub">Klinik derleme</p>
      <div class="hero-image-wrap"><img class="hero-image" src="/media/a.jpg" alt="g"></div>
    </div>
  </header>
  <main id="main-content" class="layout">
    <div class="container">
      <article class="article-shell">
        <div class="article-body" id="articleContent">
          <!-- Icindekiler -->
          <nav class="box box-toc" aria-label="Icindekiler">
            <strong class="box-title">Icindekiler</strong>
            <ol><li><a href="#ozet">Ozet</a></li></ol>
          </nav>
          <h2 id="ozet">Ozet</h2>
          <section class="box box-summary">
            <strong class="box-title">Ne anlatiyor?</strong>
            <p class="lead">Peynir alti suyu proteini...</p>
          </section>
          <p class="reveal">Gizli paragraf</p>
        </div>
      </article>
    </div>
  </main>
  <script>document.querySelectorAll('.reveal').forEach(...)</script>
</body>
</html>
"""


def _her_yol(girdi, allow_style=True, allow_ids=True):
    """Iki temizleyici yolunun ciktisini dondurur."""
    return (
        sanitize_article_html(girdi, allow_style=allow_style,
                             allow_ids=allow_ids),
        sanitize_article_html_stdlib(girdi, allow_style=allow_style,
                                     allow_ids=allow_ids),
    )


class YapısalEtiketTestleri(SimpleTestCase):
    """Yapısal (blok) etiketler korunmali — CSS kancalari kaybolmamali."""

    ETIKETLER = (
        'section', 'article', 'aside', 'header', 'footer', 'nav',
    )

    def test_yapısal_etiketler_korunur(self):
        for etiket in self.ETIKETLER:
            with self.subTest(etiket=etiket):
                girdi = f'<{etiket} class="kutu"><p>ic</p></{etiket}>'
                for cikti in _her_yol(girdi):
                    self.assertIn(f'<{etiket} class="kutu">', cikti)
                    self.assertIn('<p>ic</p>', cikti)

    def test_hero_kancası_korunur(self):
        """`class="hero"` kaybolmamali — yazarin CSS'i buna bagli."""
        for cikti in _her_yol(MAKALE_HTML):
            self.assertIn('class="hero"', cikti)
            self.assertIn('class="article-shell"', cikti)
            self.assertIn('class="article-body"', cikti)
            self.assertIn('class="box box-toc"', cikti)
            self.assertIn('class="box box-summary"', cikti)
            self.assertIn('class="layout"', cikti)

    def test_main_etıketi_div_e_donusur(self):
        """`<main>` ic ice olmamali (site kabugunda zaten bir <main> var)."""
        for cikti in _her_yol(MAKALE_HTML):
            self.assertNotIn('<main', cikti)
            self.assertIn('class="layout"', cikti)

    def test_sayfa_kabugu_etiketleri_gider_icerik_kalir(self):
        for cikti in _her_yol(MAKALE_HTML):
            self.assertNotIn('<html', cikti)
            self.assertNotIn('<body', cikti)
            self.assertNotIn('<!DOCTYPE', cikti)
            # <head> gider ama icindeki yazar CSS'i kalir.
            # (`<header` ile karismamasi icin tam etiket aranir.)
            self.assertNotIn('<head>', cikti)
            self.assertNotIn('<head ', cikti)
            self.assertIn('<style>', cikti)

    def test_yorumlar_ve_script_atanır(self):
        for cikti in _her_yol(MAKALE_HTML):
            self.assertNotIn('<!--', cikti)
            self.assertNotIn('<script', cikti)
            self.assertNotIn('querySelectorAll', cikti)

    def test_stil_izni_yoksa_style_butun_gider(self):
        for cikti in _her_yol(MAKALE_HTML, allow_style=False):
            self.assertNotIn('<style', cikti)
            # ...ama yapi korunur.
            self.assertIn('class="hero"', cikti)


class GizlemeNötrleştirmeTestleri(SimpleTestCase):
    """JS'e bagli gizleme kalici gizliyordu -> nötrleştirilmeli."""

    def test_opacity_zero_kaldirilir(self):
        css = '.reveal { opacity: 0; transform: translateY(20px); }'
        sonuc = nötrleştir_gizleme(css)
        self.assertNotIn('opacity: 0', sonuc)
        self.assertNotIn('translateY', sonuc)

    def test_visibility_hidden_kaldirilir(self):
        sonuc = nötrleştir_gizleme('.x { visibility: hidden; }')
        self.assertNotIn('visibility', sonuc)

    def test_display_none_kaldirilir(self):
        sonuc = nötrleştir_gizleme('.x { display: none; }')
        self.assertNotIn('display', sonuc)

    def test_reveal_kurali_gercek_makalede_etkisiz(self):
        """Canli makaledeki 35 paragraf `opacity: 0` ile kaliyordu."""
        for cikti in _her_yol(MAKALE_HTML):
            self.assertNotIn('opacity:0', cikti.replace(' ', ''))
            self.assertNotIn('opacity: 0', cikti)

    def test_media_print_bozulmaz(self):
        """Yazdirmada gizlemek normaldir -> dokunulmaz."""
        css = '@media print { .a { display: none; } }'
        sonuc = nötrleştir_gizleme(css)
        self.assertIn('display: none', sonuc)

    def test_sozde_oge_kurali_bozulmaz(self):
        """Dekoratif `::before` gizlemesi korunur (icerigi gizlemez)."""
        css = '.article-shell::before { display: none; }'
        sonuc = nötrleştir_gizleme(css)
        self.assertIn('display: none', sonuc)

    def test_normal_kural_bozulmaz(self):
        css = '.a { color: red; } .b { margin: 0 auto; }'
        self.assertEqual(nötrleştir_gizleme(css), css)

    def test_keyframes_bozulmaz(self):
        css = '@keyframes fadeIn { from { opacity: 0; } to { opacity: 1; } }'
        sonuc = nötrleştir_gizleme(css)
        self.assertIn('opacity: 0', sonuc)


class IdKorumaTestleri(SimpleTestCase):
    """`id` sayfa ici baglantilar (Icindekiler) icin gerekli."""

    def test_id_guvenilir_icerikte_korunur(self):
        for cikti in _her_yol(MAKALE_HTML, allow_ids=True):
            self.assertIn('id="ozet"', cikti)
            self.assertIn('href="#ozet"', cikti)

    def test_id_guvenilir_olmayan_icerikte_atinir(self):
        for cikti in _her_yol(MAKALE_HTML, allow_ids=False):
            self.assertNotIn('id="ozet"', cikti)
            # Baglanti yine durur, hedefi olmayabilir.
            self.assertIn('href="#ozet"', cikti)

    def test_name_her_zaman_atinir(self):
        for cikti in _her_yol('<a name="x" href="/y">t</a>', allow_ids=True):
            self.assertNotIn('name=', cikti)

    def test_tehlikeli_id_her_zaman_atinir(self):
        """DOM clobbering: `id="body"` sayfanin JS'ini gizleyebilir."""
        for cikti in _her_yol('<div id="body">x</div>', allow_ids=True):
            self.assertNotIn('id="body"', cikti)

    def test_gecerli_id_korunur(self):
        for cikti in _her_yol('<h2 id="ozet">O</h2>', allow_ids=True):
            self.assertIn('id="ozet"', cikti)


class YolParitesiTestleri(SimpleTestCase):
    """bs4 yolu ve stdlib yolu BIREBIR ayni sonucu vermeli.

    Sunucuda `bs4` kurulu degil (orada stdlib yolu calisir), testlerde ise
    `bs4` kurulu. Fark olursa hata sadece production'da gorunur.
    """

    GIRDILER = [
        MAKALE_HTML,
        '<head><style>.a{color:red}</style><title>T</title></head><p>x</p>',
        '<img src="x" alt="y"/>',
        '<img src="x" alt="y">',
        '<p style="color:#1976d2;text-decoration:none;">m</p>',
        '<section class="hero"><div class="c">x</div></section>',
        '<article class="shell"><p>y</p></article>',
        '<header class="hero"><h1>T</h1></header>',
        '<main class="layout"><p>z</p></main>',
        '<nav class="toc"><a href="#a">A</a></nav>',
        '<aside class="x">q</aside>',
        '<div class="kutu" data-x="1">k</div>',
        '<h2 id="ozet">Ö</h2>',
        '<p>Merhaba <strong>guzel</strong></p>',
        '<a href="https://ornek.com">l</a>',
        '<a href="https://ornek.com" target="_blank">l</a>',
        '<ul><li>bir</li></ul>',
        '<p>a &amp; b &lt;c&gt;</p>',
        '<textarea>x</textarea><p>m</p>',
        '<video controls src="v.mp4"></video>',
        '<figure><img src="a"><figcaption>f</figcaption></figure>',
        '<details open><summary>Ö</summary><p>i</p></details>',
        '<table><thead><tr><th>h</th></tr></thead><tbody><tr><td>d</td></tr></tbody></table>',
        '<span class="s">x</span><br><hr>',
    ]

    def test_iki_yol_birebir_ayni(self):
        """Yapi (etiketler, ozellikler, metin) ayni olmali.

        Bosluk farki kozmetiktir ve iki ayri HTML ayristiricidan kaynaklanir;
        normalize edilmis cikti karsilastirilir.
        """
        for girdi in self.GIRDILER:
            with self.subTest(girdi=girdi[:60]):
                bs4_cikti, stdlib_cikti = _her_yol(girdi)
                self.assertEqual(_normalize(bs4_cikti), _normalize(stdlib_cikti))

    def test_iki_yol_ayni_guvenlik_kararini_verir(self):
        for girdi in self.GIRDILER:
            with self.subTest(girdi=girdi[:60]):
                for cikti in _her_yol(girdi, allow_style=False, allow_ids=False):
                    self.assertNotIn('<script', cikti)
                    self.assertNotIn('onerror', cikti)
                    self.assertNotIn('javascript:', cikti)
                    self.assertNotIn('id="', cikti)


class KayitVeRenderTestleri(SimpleTestCase):
    """Kayitta temizlenen icerik, render'da tekrar temizlenince bozulmamali."""

    def test_cift_temizleme_idempotent(self):
        """Kayitta temizlenen icerik, render'da tekrar temizlenince bozulmamali.

        (Kullanilmayan etiketlerin etrafindaki bosluk metni iki temizleme
        arasinda farkli dagitilabilir; yapi ayni kalmalidir.)
        """
        bir = sanitize_article_html(MAKALE_HTML, allow_style=True,
                                     allow_ids=True)
        iki = sanitize_article_html(bir, allow_style=True, allow_ids=True)
        self.assertEqual(_normalize(bir), _normalize(iki))

    def test_cift_temizleme_klaslari_korur(self):
        bir = sanitize_article_html(MAKALE_HTML, allow_style=True,
                                     allow_ids=True)
        iki = sanitize_article_html_stdlib(bir, allow_style=True,
                                            allow_ids=True)
        self.assertIn('class="hero"', iki)
        self.assertIn('class="article-body"', iki)
        self.assertIn('id="ozet"', iki)


class CiftBaslikTestleri(TestCase):
    """Icerigin kendi `<h1>`'i varsa platform basligi gizlenmeli.

    Aksi halde ayni sayfada iki farkli baslik gorunuyor (platform basligi +
    yazarin hero basligi) — okuyucu hangisinin gercek baslik oldugunu
    anlayamiyor.
    """

    def setUp(self):
        from posts.models import Icerik, Kategori

        self.kategori = Kategori.objects.create(isim="Supplement")
        self.yazar = User.objects.create_user(username='yazar',
                                              password='parola123')
        self.yazar.is_superuser = True
        self.yazar.is_staff = True
        self.yazar.save()

    def _icerik(self, yazi):
        from posts.models import Icerik

        return Icerik.objects.create(
            baslik='Platform Basligi',
            yazi=yazi,
            kategori=self.kategori,
            yazar=self.yazar,
            tur='haber',
        )

    def test_kendi_basligi_varsa_platform_basligi_gizlenir(self):
        icerik = self._icerik(
            '<header class="hero"><h1>Yazarin Hero Basligi</h1></header>'
            '<p>govde</p>'
        )
        cevap = self.client.get(icerik.get_absolute_url())
        self.assertEqual(cevap.status_code, 200)
        html = cevap.content.decode('utf-8')
        # Platform basligi gizlenmis olmali.
        self.assertNotIn('<h1 class="h3 fw-bold mb-0">Platform Basligi</h1>',
                         html)
        # Yazarin basligi korunmali.
        self.assertIn('Yazarin Hero Basligi', html)

    def test_kendi_basligi_yoksa_platform_basligi_gorunur(self):
        icerik = self._icerik('<p>sadece govde</p>')
        cevap = self.client.get(icerik.get_absolute_url())
        self.assertEqual(cevap.status_code, 200)
        html = cevap.content.decode('utf-8')
        self.assertIn('<h1 class="h3 fw-bold mb-0">Platform Basligi</h1>', html)

    def test_sayfada_en_fazla_bir_h1_kalir(self):
        icerik = self._icerik(
            '<header class="hero"><h1>Yazarin Hero Basligi</h1></header>'
            '<p>govde</p>'
        )
        cevap = self.client.get(icerik.get_absolute_url())
        html = cevap.content.decode('utf-8')
        # Sadece icerigin <h1>'i kalmali.
        self.assertEqual(html.lower().count('<h1'), 1)
