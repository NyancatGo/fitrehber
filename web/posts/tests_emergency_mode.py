"""İki temizleyicinin (BeautifulSoup ve standart kütüphane) güvenlik
davranışının aynı olduğunu doğrulayan testler.

Arka plan
---------
Deploy akışı yalnızca **dosyaları** sunucuya gönderir; sunucudaki Python sanal
ortamını güncellemez. `requirements.txt`'e eklenen `beautifulsoup4` sunucuda
kurulu değilse uygulama açılmaz (HTTP 502).

Bu yüzden `posts/html_sanitizer_stdlib.py` ile BeautifulSoup olmadan da çalışan
bir allowlist temizleyicisi yazıldı.

**Kritik soru:** İki temizleyici aynı güvenliği sağlıyor mu? Bu dosya:
  1. Standart kütüphane temizleyicisinin XSS'e karşı tüm temel kuralları
     uyguladığını tek tek doğrular.
  2. İki temizleyicinin aynı girdi üzerinde **güvenlik açısından eşdeğer**
     davrandığını (ikisi de saldırıyı engeller, ikisi de meşru içeriği korur)
     doğrular — çıktı bayt-bayt aynı olmak zorunda değil, güvenlik özellikleri
     aynı olmalı.
"""

from types import SimpleNamespace
from unittest import mock

import re

from django.test import SimpleTestCase

from posts import html_sanitizer
from posts.html_sanitizer import sanitize_article_html
from posts.html_sanitizer_stdlib import sanitize_article_html_stdlib


class StandartKutuphaneTemizleyiciTestleri(SimpleTestCase):
    """bs4 OLMADAN da guvenli ve dogru temizlik yapilmali."""

    def test_script_etiketi_ve_icerigi_kaldirilir(self):
        sonuc = sanitize_article_html_stdlib('<p>Merhaba</p><script>alert(1)</script>')
        self.assertNotIn('<script', sonuc)
        self.assertNotIn('alert(1)', sonuc)
        self.assertIn('<p>Merhaba</p>', sonuc)

    def test_style_etiketi_ve_icerigi_kaldirilir(self):
        sonuc = sanitize_article_html_stdlib('<style>body{color:red}</style><p>x</p>')
        self.assertNotIn('<style', sonuc)
        self.assertNotIn('color:red', sonuc)
        self.assertIn('<p>x</p>', sonuc)

    def test_olay_ozellikleri_kaldirilir(self):
        sonuc = sanitize_article_html_stdlib(
            '<p onclick="x()" onmouseover="y()">m</p>'
        )
        self.assertNotIn('onclick', sonuc)
        self.assertNotIn('onmouseover', sonuc)
        self.assertIn('<p>m</p>', sonuc)

    def test_javascript_sema_engellenir(self):
        sonuc = sanitize_article_html_stdlib('<a href="javascript:alert(1)">t</a>')
        self.assertNotIn('javascript:', sonuc)
        self.assertIn('<a>t</a>', sonuc)

    def test_vbscript_sema_engellenir(self):
        sonuc = sanitize_article_html_stdlib('<a href="vbscript:msgbox(1)">t</a>')
        self.assertNotIn('vbscript:', sonuc)

    def test_iframe_kaldirilir(self):
        sonuc = sanitize_article_html_stdlib(
            '<iframe src="https://evil.com"></iframe><p>iyi</p>'
        )
        self.assertNotIn('<iframe', sonuc)
        self.assertIn('<p>iyi</p>', sonuc)

    def test_object_embed_form_kaldirilir(self):
        for etiket in ('object', 'embed', 'form', 'base', 'meta', 'link'):
            with self.subTest(etiket=etiket):
                sonuc = sanitize_article_html_stdlib(
                    f'<{etiket} src="x"></{etiket}><p>iyi</p>'
                )
                self.assertNotIn(f'<{etiket}', sonuc)
                self.assertIn('<p>iyi</p>', sonuc)

    def test_gorsel_data_uri_izinlidir(self):
        sonuc = sanitize_article_html_stdlib(
            '<img src="data:image/png;base64,iVBORw0KGgo=">'
        )
        self.assertIn('data:image/png;base64', sonuc)

    def test_tehlikeli_data_uri_engellenir(self):
        sonuc = sanitize_article_html_stdlib(
            '<img src="data:text/html;base64,PHNjcmlwdD4=">'
        )
        self.assertNotIn('data:text/html', sonuc)

    def test_id_ve_name_ozellikleri_atilir(self):
        """DOM clobbering korumasi."""
        sonuc = sanitize_article_html_stdlib('<div id="body" name="x">m</div>')
        self.assertNotIn('id=', sonuc)
        self.assertNotIn('name=', sonuc)

    def test_style_ozelliginde_url_ve_expression_temizlenir(self):
        sonuc = sanitize_article_html_stdlib(
            '<p style="background:url(javascript:alert(1))">m</p>'
        )
        self.assertNotIn('url(', sonuc)
        self.assertNotIn('javascript:', sonuc)

    def test_normal_inline_style_korunur(self):
        """CKEditor formatlamasi inline style kullanir — atilmamali."""
        sonuc = sanitize_article_html_stdlib(
            '<span style="color:#ff0000">kirmizi</span>'
        )
        self.assertIn('color:#ff0000', sonuc)

    def test_meşru_icerik_korunur(self):
        icerik = (
            '<h2>Baslik</h2><p><strong>kalin</strong> <em>italik</em></p>'
            '<ul><li>bir</li><li>iki</li></ul>'
            '<table><tr><td>hucre</td></tr></table>'
            '<a href="https://ornek.com">link</a>'
            '<img src="/media/x.jpg" alt="gorsel">'
        )
        sonuc = sanitize_article_html_stdlib(icerik)
        for parca in (
            '<h2>Baslik</h2>', '<strong>kalin</strong>', '<em>italik</em>',
            '<li>bir</li>', '<td>hucre</td>', 'href="https://ornek.com"',
            'src="/media/x.jpg"', 'alt="gorsel"',
        ):
            with self.subTest(parca=parca):
                self.assertIn(parca, sonuc)

    def test_yorumlar_ve_doctype_atilir(self):
        sonuc = sanitize_article_html_stdlib(
            '<!doctype html><!-- yorum --><p>metin</p>'
        )
        self.assertNotIn('<!--', sonuc)
        self.assertNotIn('doctype', sonuc)
        self.assertIn('<p>metin</p>', sonuc)

    def test_target_blank_linke_noopener_eklenir(self):
        sonuc = sanitize_article_html_stdlib(
            '<a href="https://x.com" target="_blank">t</a>'
        )
        self.assertIn('noopener', sonuc)
        self.assertIn('noreferrer', sonuc)

    def test_bos_girdi_guvenli(self):
        self.assertEqual(sanitize_article_html_stdlib(''), '')


class DiferansiyelGuvenlikTestleri(SimpleTestCase):
    """Iki temizleyici ayni girdide ayni guvenlik kararlarini vermeli."""

    GIRDILER = [
        '<p>Merhaba</p><script>alert(1)</script>',
        '<p onclick="x()">m</p><img src="y" onerror="alert(1)">',
        '<a href="javascript:alert(1)">t</a>',
        '<style>body{color:red}</style><p>x</p>',
        '<iframe src="https://evil.com"></iframe><p>iyi</p>',
        '<div id="body"><p>m</p></div>',
        '<img src="data:text/html;base64,PHNjcmlwdD4=">',
        '<h2>B</h2><p><strong>k</strong></p><ul><li>bir</li></ul>',
        '<a href="https://ornek.com" target="_blank">l</a>',
        '<p style="color:red">kirmizi</p>',
        '<p>Metin &amp; kacis &lt;test&gt;</p>',
        '<object data="x"></object><embed src="y">',
    ]

    def _guvenlik_ozellikleri(self, html):
        """Ciktinin guvenlik acisindan onemli ozellikleri (digerinden bagimsiz)."""
        return {
            'script_yok': '<script' not in html.lower(),
            'style_yok': '<style' not in html.lower(),
            'iframe_yok': '<iframe' not in html.lower(),
            'object_yok': '<object' not in html.lower(),
            'embed_yok': '<embed' not in html.lower(),
            'on_yok': 'onclick=' not in html.lower() and 'onerror=' not in html.lower(),
            'javascript_yok': 'javascript:' not in html.lower(),
            'vbscript_yok': 'vbscript:' not in html.lower(),
            'data_html_yok': 'data:text/html' not in html.lower(),
            'id_yok': 'id="' not in html.lower(),
            'style_url_yok': 'url(' not in html.lower(),
        }

    def test_iki_temizleyici_ayni_guvenlik_kararini_verir(self):
        for girdi in self.GIRDILER:
            with self.subTest(girdi=girdi[:40]):
                bs4_cikti = sanitize_article_html(girdi)
                stdlib_cikti = sanitize_article_html_stdlib(girdi)
                self.assertEqual(
                    self._guvenlik_ozellikleri(bs4_cikti),
                    self._guvenlik_ozellikleri(stdlib_cikti),
                    'Iki temizleyici farkli guvenlik karari verdi.',
                )

    def test_iki_temizleyici_guvenli_sonuc_verir(self):
        for girdi in self.GIRDILER:
            with self.subTest(girdi=girdi[:40]):
                for cikti in (
                    sanitize_article_html(girdi),
                    sanitize_article_html_stdlib(girdi),
                ):
                    ozellikler = self._guvenlik_ozellikleri(cikti)
                    for ad, deger in ozellikler.items():
                        self.assertTrue(deger, f'{ad} ihlali: {cikti[:120]}')

    def test_iki_temizleyici_meşru_icerigi_korur(self):
        ornekler = [
            ('<h2>Baslik</h2><p><strong>kalin</strong></p>', ['<h2>Baslik</h2>', '<strong>kalin</strong>']),
            ('<ul><li>bir</li></ul>', ['<li>bir</li>']),
            ('<a href="https://ornek.com">link</a>', ['href="https://ornek.com"']),
            ('<p style="color:red">kirmizi</p>', ['color:red']),
        ]
        for girdi, beklenenler in ornekler:
            with self.subTest(girdi=girdi[:40]):
                for cikti in (
                    sanitize_article_html(girdi),
                    sanitize_article_html_stdlib(girdi),
                ):
                    for beklenen in beklenenler:
                        self.assertIn(beklenen, cikti)


class StyleIzinTestleri(SimpleTestCase):
    """`<style>` bloklari (yazarin ozel CSS'i) kurala gore.

    Politika:
      * Superuser'a ait icerik (makale/haber) -> <style> KORUNUR
      * Duzenli kullanici icerigi (soru)      -> <style> ATILIR

    Sebep: duzenli kullanici CSS ile sahte bir giris formu overlay'i
    yapabilirdi (CSS/phishing) — yoneticinin sifresi calinirdi.
    """

    CSS = '.ozel-baslik { color: #ff0000; font-size: 22px; }'

    def test_allow_style_true_ile_korunur(self):
        sonuc = sanitize_article_html(
            f'<style>{self.CSS}</style><p>metin</p>', allow_style=True,
        )
        self.assertIn('<style>', sonuc)
        self.assertIn('color: #ff0000', sonuc)
        self.assertIn('<p>metin</p>', sonuc)

    def test_allow_style_false_ile_atilir(self):
        sonuc = sanitize_article_html(
            f'<style>{self.CSS}</style><p>metin</p>', allow_style=False,
        )
        self.assertNotIn('<style>', sonuc)
        self.assertNotIn('color: #ff0000', sonuc)
        self.assertIn('<p>metin</p>', sonuc)

    def test_allow_style_true_da_script_yine_atilir(self):
        """CSS'e izin vermek script'e izin vermek demek DEGIL."""
        sonuc = sanitize_article_html(
            '<style>.a{color:red}</style><script>alert(1)</script><p>m</p>',
            allow_style=True,
        )
        self.assertIn('<style>', sonuc)
        self.assertNotIn('<script', sonuc)
        self.assertNotIn('alert(1)', sonuc)

    def test_css_import_engellenir(self):
        """@import dis CSS yukleme — takip/veri sizdirma vektoru."""
        sonuc = sanitize_article_html(
            '<style>@import url("https://evil.com/x.css"); .a{color:red}</style>',
            allow_style=True,
        )
        self.assertNotIn('@import', sonuc)
        self.assertIn('color:red', sonuc)

    def test_css_erken_kapatma_engellenir(self):
        """</style> ile blok erken kapatilip etiket enjekte edilemez."""
        sonuc = sanitize_article_html(
            '<style>.a{color:red}</style><script>alert(1)</script>',
            allow_style=True,
        )
        self.assertNotIn('<script', sonuc)

    def test_iki_yol_ayni_sonuc_verir(self):
        """bs4 ve stdlib ayni girdide ayni CSS kararini vermeli."""
        girdi = f'<style>{self.CSS}</style><p>metin</p>'
        for allow in (True, False):
            with self.subTest(allow=allow):
                bs4_cikti = sanitize_article_html(girdi, allow_style=allow)
                stdlib_cikti = sanitize_article_html_stdlib(girdi, allow_style=allow)
                self.assertEqual(
                    ('<style>' in bs4_cikti), ('<style>' in stdlib_cikti),
                )
                self.assertEqual(
                    'color: #ff0000' in bs4_cikti,
                    'color: #ff0000' in stdlib_cikti,
                )


class StylesheetLinkTestleri(SimpleTestCase):
    """`<link rel="stylesheet">` yalnizca izinli hostlardan ve superuser
    iceriginde korunur.

    Yazarin makalesi sayfa kopyasi oldugu icin `<head>` icinde Google Fonts
    stil baglantisi vardir; sanitizer onu dusuruyordu. Simdi izinli hostlardan
    gelen stil sayfalari geri geliyor.
    """

    IZINLI = (
        '<link rel="stylesheet" '
        'href="https://fonts.googleapis.com/css2?family=Inter&display=swap">'
    )
    IZINSIZ = '<link rel="stylesheet" href="https://evil.com/x.css">'

    def test_izinli_host_ve_superuser_ile_korunur(self):
        sonuc = sanitize_article_html(self.IZINLI, allow_style=True)
        self.assertIn('fonts.googleapis.com', sonuc)
        self.assertIn('rel="stylesheet"', sonuc)

    def test_izinsiz_host_atilir(self):
        for allow in (True, False):
            with self.subTest(allow=allow):
                sonuc = sanitize_article_html(self.IZINSIZ, allow_style=allow)
                self.assertNotIn('evil.com', sonuc)

    def test_diger_link_turleri_atilir(self):
        """icon/canonical/preconnect icerik icinde anlamsiz."""
        for link in (
            '<link rel="icon" href="/favicon.ico">',
            '<link rel="canonical" href="https://x.com/a">',
            '<link rel="preconnect" href="https://fonts.gstatic.com">',
            '<link rel="preload" href="https://evil.com/x.js" as="script">',
        ):
            with self.subTest(link=link):
                sonuc = sanitize_article_html(link, allow_style=True)
                self.assertNotIn('<link', sonuc)

    def test_iki_yol_ayni_karar_verir(self):
        for girdi in (self.IZINLI, self.IZINSIZ):
            with self.subTest(girdi=girdi[:40]):
                bs4_cikti = sanitize_article_html(girdi, allow_style=True)
                stdlib_cikti = sanitize_article_html_stdlib(
                    girdi, allow_style=True
                )
                self.assertEqual(
                    'fonts.googleapis.com' in bs4_cikti,
                    'fonts.googleapis.com' in stdlib_cikti,
                )


class StyleIziKuralTestleri(SimpleTestCase):
    """Hangi icerikte <style> korunur?"""

    def test_makalede_izin_var(self):
        from posts.templatetags.posts_image_tags import _style_izni_var

        yazar = SimpleNamespace(is_superuser=True)
        icerik = SimpleNamespace(tur='haber', yazar=yazar)
        self.assertTrue(_style_izni_var(icerik))

    def test_superuser_soruda_izin_var(self):
        from posts.templatetags.posts_image_tags import _style_izni_var

        yazar = SimpleNamespace(is_superuser=True)
        icerik = SimpleNamespace(tur='soru', yazar=yazar)
        self.assertTrue(_style_izni_var(icerik))

    def test_duzenli_kullanici_soruda_izin_yok(self):
        from posts.templatetags.posts_image_tags import _style_izni_var

        yazar = SimpleNamespace(is_superuser=False)
        icerik = SimpleNamespace(tur='soru', yazar=yazar)
        self.assertFalse(_style_izni_var(icerik))

    def test_icerik_yoksa_izin_yok(self):
        from posts.templatetags.posts_image_tags import _style_izni_var

        self.assertFalse(_style_izni_var(None))


class CssScopeTestleri(SimpleTestCase):
    """Yapıştırılan CSS icerik alanina baglanmali (CSS scoping).

    Yazarin makalesi bazen tam bir sayfanin kopyasi olarak kaydedilir; o
    sayfanin CSS'i `*`, `html`, `body`, `.reading-progress { position: fixed;
    z-index: 9999 }` gibi GLOBAL kurallar icerir. Kapsamasiz uygulanirsa
    sitenin butun duzeni bozulur ve bazi sayfalarda icerik TAMAMEN
    gorunmez olur.
    """

    def test_global_seciciler_kapsama_baglanir(self):
        from posts.html_sanitizer_stdlib import scope_css

        css = (
            ':root { --primary: #4f46e5; }'
            '*, *::before, *::after { box-sizing: border-box; }'
            'html { scroll-behavior: smooth; }'
            'body { margin: 0; }'
            '.container { width: 100%; }'
        )
        sonuc = scope_css(css)
        self.assertIn('.icerik-metni *', sonuc)
        self.assertIn('.icerik-metni html', sonuc)
        self.assertIn('.icerik-metni body', sonuc)
        self.assertIn('.icerik-metni .container', sonuc)
        # :root -> kapsam (CSS degiskenleri icerik alaninda tanimlanir)
        self.assertIn('.icerik-metni{', sonuc.replace(' ', ''))
        # Kapsam disi kural KALMAMALI: her secici scope ile baslamali.
        from posts.html_sanitizer_stdlib import _split_selectors

        for blok in re.findall(r'([^{}]+)\{[^{}]*\}', sonuc):
            seciciler = blok.split('{')[0].strip()
            if seciciler.startswith('@'):
                continue
            for s in _split_selectors(seciciler):
                s = s.strip()
                if not s:
                    continue
                self.assertTrue(
                    s == '.icerik-metni' or s.startswith('.icerik-metni '),
                    f'Kapsam disi secici kaldi: {s!r}',
                )

    def test_scope_idempotent(self):
        """Ayni CSS iki kez scope'lanirsa tekrar prefix olmaz."""
        from posts.html_sanitizer_stdlib import scope_css

        css = '.container { width: 100%; }'
        bir = scope_css(css)
        iki = scope_css(bir)
        self.assertEqual(bir, iki)

    def test_media_sorgusu_icinde_de_scope_olur(self):
        from posts.html_sanitizer_stdlib import scope_css

        css = '@media (max-width: 700px) { body { font-size: 12px; } }'
        sonuc = scope_css(css)
        self.assertIn('@media', sonuc)
        self.assertIn('.icerik-metni body', sonuc)

    def test_font_face_degistirilmez(self):
        """@font-face'in secicisi yok — onu bozmayiz."""
        from posts.html_sanitizer_stdlib import scope_css

        css = '@font-face { font-family: "Inter"; src: url("/f.woff2"); }'
        sonuc = scope_css(css)
        self.assertIn('@font-face', sonuc)
        self.assertIn('font-family', sonuc)

    def test_import_engellenir(self):
        from posts.html_sanitizer_stdlib import temizle_css

        css = '@import url("https://evil.com/x.css"); .a { color: red; }'
        sonuc = temizle_css(css)
        self.assertNotIn('@import', sonuc)
        self.assertIn('color: red', sonuc)

    def test_yapistirilan_sayfa_css_i_kapsamli_cikar(self):
        """Gercek dunyadan gelen tipik bir yapistirilan CSS blogu."""
        from posts.html_sanitizer_stdlib import scope_css

        css = (
            ':root{--surface:#fff}'
            '*,*::before,*::after{box-sizing:border-box}'
            'html{scroll-behavior:smooth}'
            'body{margin:0;font-family:Inter,sans-serif}'
            'img{max-width:100%;display:block}'
            'a{text-decoration:none;color:inherit}'
            '.reading-progress{position:fixed;inset:0 auto auto 0;width:0%;height:4px;z-index:9999}'
            '.hero::before{content:"";position:absolute;inset:0}'
            '.container{width:min(var(--max),calc(100% - 32px))}'
            '@media (max-width:700px){.container{width:100%}}'
        )
        sonuc = scope_css(css)
        for beklenen in (
            '.icerik-metni *',
            '.icerik-metni html',
            '.icerik-metni body',
            '.icerik-metni img',
            '.icerik-metni a',
            '.icerik-metni .reading-progress',
            '.icerik-metni .hero::before',
            '.icerik-metni .container',
        ):
            with self.subTest(beklenen=beklenen):
                self.assertIn(beklenen, sonuc)
        # @media icinde de kapsam var
        normalize = sonuc.replace(' ', '')
        self.assertIn('@media(max-width:700px){.icerik-metni.container', normalize)

    def test_temizleyici_iciinde_scopeleme_calisir(self):
        """Uctan uca: sanitize_article_html(allow_style=True) scoped uretmeli."""
        css = 'body{margin:0} .x{color:red}'
        sonuc = sanitize_article_html(
            f'<style>{css}</style><p>m</p>', allow_style=True,
        )
        self.assertIn('.icerik-metni body', sonuc)
        self.assertIn('.icerik-metni .x', sonuc)

        sonuc2 = sanitize_article_html_stdlib(
            f'<style>{css}</style><p>m</p>', allow_style=True,
        )
        self.assertIn('.icerik-metni body', sonuc2)
        self.assertIn('.icerik-metni .x', sonuc2)

    def test_iki_yol_ayni_scope_uretir(self):
        css = 'body{margin:0} .x{color:red} @media (max-width:700px){.y{color:blue}}'
        bs4_cikti = sanitize_article_html(
            f'<style>{css}</style>', allow_style=True,
        )
        stdlib_cikti = sanitize_article_html_stdlib(
            f'<style>{css}</style>', allow_style=True,
        )
        self.assertIn('.icerik-metni body', bs4_cikti)
        self.assertIn('.icerik-metni body', stdlib_cikti)


class FallbackKullanilmiyorTestleri(SimpleTestCase):
    """Temizleyici ÇÖKMEYECEK, gerçekten çalışıyor olmalı.

    `sanitize_article_html_stdlib` hata olursa "her şeyi kaçır" moduna düşer
    (güvenli ama bozuk görünüm). Bu sessiz düşüş bir hatayı gizleyebildiği
    için testler, gerçek HTML üretildiğini doğrular.
    """

    def test_gercek_html_uretir_kaçirilmis_degil(self):
        sonuc = sanitize_article_html_stdlib(
            '<p style="color:red">kirmizi</p>'
        )
        # Kaçırma modunda sonuç "&lt;p style=..." olurdu.
        self.assertIn('<p style="color:red">', sonuc)
        self.assertNotIn('&lt;p', sonuc)

    def test_style_ozelligi_olmayan_girdide_de_gercek_html(self):
        sonuc = sanitize_article_html_stdlib('<h2>Baslik</h2><p>Paragraf</p>')
        self.assertIn('<h2>Baslik</h2>', sonuc)
        self.assertNotIn('&lt;h2', sonuc)

    def test_ayar_ozelligi_olan_girdilerde_de_gercek_html(self):
        """Ayar (attribute) iceren girdiler de fallback'e dusmemeli."""
        for girdi in (
            '<a href="https://x.com">l</a>',
            '<img src="/a.jpg" alt="x">',
            '<td colspan="2">h</td>',
        ):
            with self.subTest(girdi=girdi):
                sonuc = sanitize_article_html_stdlib(girdi)
                self.assertNotIn('&lt;', sonuc)

    def test_modul_import_edilebilir_ve_temizleyici_calisiyor(self):
        """Kod seviyesi hata (NameError vb) olmamali."""
        from posts import html_sanitizer_stdlib

        self.assertTrue(hasattr(html_sanitizer_stdlib, 'sanitize_article_html_stdlib'))
        # Hiçbir girdide istisna fırlatılmamalı.
        for girdi in (
            '', '<p>x</p>', '<p style="a:b">x</p>', '<a href="x">y</a>',
            '<img src="x" onerror="y">', '<<>><p>k</p>', '<p>' * 50,
        ):
            with self.subTest(girdi=girdi[:20]):
                sanitize_article_html_stdlib(girdi)

    def test_mutfak_sink_her_dal_gercek_html_uretir(self):
        """Her handler dalı (starttag/startendtag/endtag/data/comment/decl/pi)
        çalıştırılır ve çıktı GERÇEK HTML olmalı (kaçırılmış metin değil).

        Bu test, kod seviyesi bir hatanın (ör. NameError) exception
        fallback'ine düşmesini yakalar: fallback kaçırma üretirdi.
        """
        girdi = (
            '<!DOCTYPE html>\n'
            '<!-- yorum -->\n'
            '<?pi veri ?>\n'
            '<html lang="tr"><head><title>Baslik</title></head>'
            '<body>'
            '<h1 class="baslik" id="gizli">Ana</h1>'
            '<p style="color:red;font-weight:bold">Paragraf <strong>kalin</strong></p>'
            '<a href="https://ornek.com" target="_blank" rel="noopener">Link</a>'
            '<img src="/media/a.jpg" alt="Gorsel" width="10" height="20">'
            '<br><hr>'
            '<ul><li>bir</li><li>iki</li></ul>'
            '<ol start="3"><li>uc</li></ol>'
            '<table><caption>Bas</caption><thead><tr><th scope="col">H</th></tr></thead>'
            '<tbody><tr><td colspan="2">Hucre</td></tr></tbody></table>'
            '<blockquote cite="https://kaynak.com">Alinti</blockquote>'
            '<figure><img src="/m/f.webp" alt="F"><figcaption>Alt</figcaption></figure>'
            '<pre><code>kod</code></pre>'
            '<del datetime="2020-01-01">sil</del><ins>ekle</ins>'
            '<time datetime="2020-01-01">zaman</time>'
            '<details open><summary>Ozet</summary>Ic</details>'
            '</body></html>'
        )
        sonuc = sanitize_article_html_stdlib(girdi)
        # Kaçırma moduna düşmemiş olmalı.
        self.assertNotIn('&lt;', sonuc)
        self.assertNotIn('&amp;lt;', sonuc)
        # Gerçek HTML üretilmiş olmalı.
        self.assertIn('<h1 class="baslik">', sonuc)
        self.assertIn('<strong>kalin</strong>', sonuc)
        self.assertIn('<td colspan="2">Hucre</td>', sonuc)
        self.assertIn('<figcaption>Alt</figcaption>', sonuc)
        self.assertIn('<details open="">', sonuc)
        # Tehlikeli olanlar gitmiş olmalı.
        self.assertNotIn('<script', sonuc)
        self.assertNotIn('<style', sonuc)
        self.assertNotIn('<head', sonuc)
        self.assertNotIn('<html', sonuc)
        self.assertNotIn('<!--', sonuc)
        self.assertNotIn('id="gizli"', sonuc)


class BS4YokkenTopluDavranisTestleri(SimpleTestCase):
    """BS4_KURULU=False iken ana fonksiyon yedek yola dusmeli."""

    def test_yedek_yola_duser(self):
        with mock.patch.object(html_sanitizer, 'BS4_KURULU', False):
            sonuc = sanitize_article_html(
                '<p>Merhaba</p><script>alert(1)</script>'
            )
        self.assertNotIn('<script', sonuc)
        self.assertIn('<p>Merhaba</p>', sonuc)

    def test_yedek_yol_icerigi_bozmaz(self):
        """Acil durumda sayfa metin olarak degil, DOGRU HTML olarak gorunmeli."""
        with mock.patch.object(html_sanitizer, 'BS4_KURULU', False):
            sonuc = sanitize_article_html(
                '<h2>Baslik</h2><p>Paragraf</p><ul><li>madde</li></ul>'
            )
        self.assertIn('<h2>Baslik</h2>', sonuc)
        self.assertIn('<p>Paragraf</p>', sonuc)
        self.assertIn('<li>madde</li>', sonuc)

    def test_sanitizer_her_zaman_mevcut(self):
        self.assertTrue(html_sanitizer.is_sanitizer_available())


class FormKayitDavranisiTestleri(SimpleTestCase):
    """Kayit yolu da temizleme yapmali (bs4 yokken de)."""

    def _form(self, yazi):
        from posts.forms import IcerikFormu

        form = IcerikFormu()
        form.cleaned_data = {'yazi': yazi}
        return form

    def test_kayit_temizler(self):
        form = self._form('<p>Merhaba</p><script>alert(1)</script>')
        temizlenen = form.clean_yazi()
        self.assertNotIn('<script', temizlenen)
        self.assertIn('<p>Merhaba</p>', temizlenen)

    def test_kayit_bs4_yokken_de_temizler(self):
        with mock.patch.object(html_sanitizer, 'BS4_KURULU', False):
            form = self._form('<p>Merhaba</p><script>alert(1)</script>')
            temizlenen = form.clean_yazi()
        self.assertNotIn('<script', temizlenen)
        self.assertIn('<p>Merhaba</p>', temizlenen)

    def test_cift_kacirma_olmaz(self):
        """Kayıtta temizlenen içerik, render'da tekrar temizlenince bozulmamalı."""
        form = self._form('<p>Merhaba</p><script>alert(1)</script>')
        bir = form.clean_yazi()
        iki = sanitize_article_html(bir)
        self.assertEqual(bir, iki)
