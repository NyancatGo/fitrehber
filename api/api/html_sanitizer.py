"""Kullanıcı içeriğindeki HTML'i güvenli hale getirir (stored XSS koruması).

Neden bu modül var?

* WEB tarafında CKEditor `<script>`/`<style>` etiketlerine **açıkça** izin
  veriyor (``posts/templates/ekle.html`` → ``ForceScriptStyleSupportPlugin``).
* Mobil API'den ``POST /api/icerikler/`` ile içerik oluşturulabiliyor ve
  içerik gövdesi **hiçbir yerde temizlenmiyordu**.
* İçerik WEB'de ``mark_safe`` ile **HAM** olarak render ediliyor
  (``{{ icerik.yazi|local_image_attrs }}``).

Yani kayıtlı bir kullanıcı, kalıcı (stored) XSS enjekte edebiliyordu.

Parite notu
-----------
Bu modül, `web/` klasöründeki ``web/posts/html_sanitizer.py`` ile **birebir aynı**
kuralları uygular (bs4 yolu). Altındaki ``html_sanitizer_stdlib`` modülü de
WEB'in kopyasıdır; bs4 kurulu değilse o yola düşülür.

`web/` ve `api/` production'da ayrı cPanel hesaplarında ayrı ayrı deploy edildiği için ortak bir
paket yerine golden-vector testleriyle senkron tutuluyor
(``web/posts/tests_parite.py`` ve ``api/api/tests.py``).

API tarafında ``<style>`` **her zaman** atılır: API'den içerik oluşturan
normal kullanıcı CSS/phishing overlay'i yapabilirdi. Yalnızca superuser'ın
WEB arayüzünden yazdığı makalelerde yazarın CSS'i korunur (koruma orada da
aynı allowlist kurallarıyla yapılır).
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

try:
    from bs4 import BeautifulSoup
    from bs4 import Comment
    from bs4 import Doctype
    from bs4 import NavigableString

    BS4_KURULU = True
except ImportError:  # pragma: no cover - sunucuda bs4 yoksa
    BeautifulSoup = None
    Comment = None
    Doctype = None
    NavigableString = None
    BS4_KURULU = False

# bs4 yokken bir kez uyari yaz (her istekte log tasmasin).
_BS4_UYARISI_VERILDI = False


def sanitize_article_html(html: str) -> str:
    """Tehlikeli etiket/ozellikleri temizlenmis HTML dondurur.

    Metin icerigi korunur; yalnizca script/style/iframe gibi etiketler ve
    calistirilabilir ozellikler kaldirilir.

    WEB ile birebir ayni davranis (parite):
      * `<html>` / `<body>` / `<head>` etiketleri ATILIR, icerikleri korunur,
      * `<main>` etiketi `<div>`'e donusturulur (ic ice olmamali),
      * allowlist disi etiketler ATILIR, icerikleri korunur,
      * `id` / `name` ozellikleri atilir (DOM clobbering korumasi),
      * ozellik beyaz listesi uygulanir (ayni fonksiyon).
    """
    if not html:
        return html or ''

    if not BS4_KURULU:
        global _BS4_UYARISI_VERILDI
        if not _BS4_UYARISI_VERILDI:
            _BS4_UYARISI_VERILDI = True
            logger.warning(
                'beautifulsoup4 kurulu degil; standart kutuphane tabanli '
                'allowlist temizleyici kullaniliyor.'
            )
        from .html_sanitizer_stdlib import sanitize_article_html_stdlib

        return sanitize_article_html_stdlib(html, allow_style=False,
                                             allow_ids=False)

    from .html_sanitizer_stdlib import (
        ALLOWED_TAGS,
        RAW_TEXT_TAGS,
        filtrele_ozellikleri,
    )

    soup = BeautifulSoup(html, 'html.parser')

    # 0) Doctype ve HTML yorumlari atilir (stdlib yoluyla ayni).
    for doctype in soup.find_all(string=lambda t: isinstance(t, Doctype)):
        doctype.extract()
    for yorum in soup.find_all(string=lambda t: isinstance(t, Comment)):
        yorum.extract()

    # 0b) `<main>` ic ice olmamalidir -> `<div>`'e donusturulur.
    for tag in soup.find_all('main'):
        tag.name = 'div'

    # 1) Raw text etiketleri (script, textarea, title, iframe ...): etiket ve
    #    icerik birlikte gider. stdlib yoluyla ayni.
    for tag in soup.find_all(list(RAW_TEXT_TAGS)):
        tag.decompose()

    # 1b) `<style>` ve `<link>` API'de her zaman atilir (CSS/phishing korumasi).
    for tag in soup.find_all('style'):
        tag.decompose()
    for tag in soup.find_all('link'):
        tag.decompose()

    # 2) Sayfa kabugu etiketleri (html/body/head): etiket gider, icerik kalir.
    for etiket in ('html', 'body', 'head'):
        for tag in soup.find_all(etiket):
            tag.unwrap()

    # 3) Allowlist disi diger etiketler: etiket gider, icerik korunur.
    for tag in list(soup.find_all(True)):
        ad = (tag.name or '').lower()
        if ad in ALLOWED_TAGS:
            continue
        tag.unwrap()

    # 4) Ozellik beyaz listesi (stdlib yoluyla AYNI fonksiyon).
    for tag in soup.find_all(True):
        ham_ozellikler = []
        for ad, deger in tag.attrs.items():
            if isinstance(deger, (list, tuple)):
                deger = ' '.join(str(d) for d in deger)
            ham_ozellikler.append((ad, deger))
        ozellikler = filtrele_ozellikleri(
            (tag.name or '').lower(), ham_ozellikler, allow_ids=False,
        )
        tag.attrs.clear()
        for ad, deger in ozellikler:
            tag.attrs[ad] = deger

    return str(soup)
