"""Kullanıcı içeriğindeki HTML'i güvenli hale getirir (stored XSS koruması).

Neden bu modül var?

* CKEditor'da ``<script>`` ve ``<style>`` etiketlerine **açıkça** izin veriliyor
  (``posts/templates/ekle.html`` → ``ForceScriptStyleSupportPlugin`` →
  ``dataFilter.allowElement('script')``).
* Düzenli (superuser olmayan) kullanıcılar ``tur=soru`` içeriği oluşturabiliyor
  (``posts/views.py`` → ``icerik_ekle``; sadece ``tur=haber`` superuser'a özel).
* İçerik gövdesi ``{{ icerik.yazi|local_image_attrs }}`` ile **HAM** olarak
  render ediliyor (``mark_safe``) → tarayıcı ``<script>`` etiketini çalıştırır.

Yani kayıtlı bir kullanıcı, site yöneticisinin oturumunda çalışan kalıcı
(stored) XSS enjekte edebilirdi.

Parite notu: Mobil API aynı etiket listesini **zaten** temizliyor
(``fitrehber-api/api/serializers.py`` → ``_normalize_article_blocks``). Bu
modül aynı listeyi kullanır; böylece WEB ile mobil aynı içeriği gösterir.
"""

from __future__ import annotations

import html as html_lib
import logging
import re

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

# bs4 yokken uyariyi sadece bir kez yaz (her istekte log tasmasin).
_BS4_UYARISI_VERILDI = False

# API'nin mobil normalizer'ı ile AYNI liste (parite).
# `iframe` mobilde de desteklenmiyor (proje genelinde hiçbir yerde kullanılmıyor).
# NOT: `style` bu listede DEĞİL — yazarın makale CSS'i korunabilsin diye
# ayrıca ele alınıyor (yalnızca superuser içeriğinde).
DANGEROUS_TAGS = (
    'script',
    'head',
    'meta',
    'noscript',
    'iframe',
    'object',
    'embed',
    'applet',
    'base',
    'form',
    'template',
)

# URL nitelikleri — bunlarda javascript: / vbscript: / tehlikeli data: engellenir.
URL_ATTRIBUTES = ('href', 'src', 'xlink:href', 'action', 'formaction', 'poster')

# data: URI sadece gorsel icin (inline base64 gorseller) serbest.
_DATA_IMAGE_RE = re.compile(r'^data:image/(png|jpe?g|gif|webp|avif);base64,', re.IGNORECASE)
_SAFE_DATA_IMAGE_RE = re.compile(r'^data:image/', re.IGNORECASE)
_UNSAFE_SCHEME_RE = re.compile(r'^\s*(javascript|vbscript|data|file)\s*:', re.IGNORECASE)


def is_sanitizer_available() -> bool:
    """Temizleme her zaman mümkün.

    BeautifulSoup kurulu değilse standart kütüphane tabanlı allowlist
    temizleyici (`html_sanitizer_stdlib`) devreye girer. Yani bu fonksiyon
    artık her zaman True döner; geriye dönük uyumluluk için duruyor.
    """
    return True


def _is_event_handler(attr_name: str) -> bool:
    """`onclick`, `onerror`, `onload` ... gibi olay ozellikleri."""
    return attr_name.lower().startswith('on')


def _is_safe_url(value: str) -> bool:
    if value is None:
        return True
    stripped = value.strip()
    if not stripped:
        return True
    # once data: gorselleri, sonra tehlikeli sema kontrolu
    if _DATA_IMAGE_RE.match(stripped):
        return True
    if _SAFE_DATA_IMAGE_RE.match(stripped):
        return False
    if _UNSAFE_SCHEME_RE.match(stripped):
        return False
    return True


def sanitize_article_html(html: str, allow_style: bool = False,
                          allow_ids: bool = False) -> str:
    """Tehlikeli etiket/ozellikleri temizlenmis HTML dondurur.

    Metin icerigi korunur; yalnizca script/style/iframe gibi etiketler ve
    calistirilabilir ozellikler kaldirilir.

    `allow_style=True` ise `<style>` bloklari **korunur** — yazarin makale
    icin yazdigi ozel CSS kaybolmasin. Yalnizca superuser'a ait icerikte
    kullanilmalidir: duzenli kullanici "soru" iceriginde CSS ile sahte bir
    giris formu overlay'i yapip yoneticinin sifresini calabilirdi.

    `allow_ids=True` ise `id` oznitelikleri korunur (sayfa ici baglantilar /
    Icindekiler). Ayni guven seviyesi gerekir.

    **BeautifulSoup kurulu degilse** standart kutuphanedeki allowlist
    temizleyicisi kullanilir (`html_sanitizer_stdlib`). Boylece site, sunucudaki
    sanal ortamda `beautifulsoup4` kurulu olmasa da 502 vermez ve icerigi DOGRU
    gosterir. Iki yolun guvenlik davranisi `posts/tests_emergency_mode.py`
    icindeki diferansiyel testlerle karsilastirilir.
    """
    if not html:
        return html or ''

    if not BS4_KURULU:
        global _BS4_UYARISI_VERILDI
        if not _BS4_UYARISI_VERILDI:
            _BS4_UYARISI_VERILDI = True
            logger.warning(
                'beautifulsoup4 kurulu degil; standart kutuphane tabanli '
                'allowlist temizleyici kullaniliyor. Kalici cozum: sunucudaki '
                'venv\'e pip install -r requirements.txt'
            )
        from .html_sanitizer_stdlib import sanitize_article_html_stdlib

        return sanitize_article_html_stdlib(html, allow_style=allow_style,
                                             allow_ids=allow_ids)

    soup = BeautifulSoup(html, 'html.parser')

    from .html_sanitizer_stdlib import (
        ALLOWED_TAGS,
        ALLOWED_STYLESHEET_HOSTS,
        RAW_TEXT_TAGS,
        filtrele_ozellikleri,
        nötrleştir_gizleme,
        scope_css,
        temizle_css,
    )

    # 0) Doctype ve HTML yorumlari: stdlib yolunda atilir -> ayni sonuc.
    for doctype in soup.find_all(
        string=lambda t: isinstance(t, Doctype)
    ):
        doctype.extract()
    for yorum in soup.find_all(
        string=lambda t: isinstance(t, Comment)
    ):
        yorum.extract()

    # 0b) `<main>` ic ice olmamalidir (site kabugunda zaten bir <main> var)
    #     -> `<div>`'e donusturulur; class kancasi korunur.
    for tag in soup.find_all('main'):
        tag.name = 'div'

    # 1) Raw text etiketleri (script, textarea, title, iframe ...): etiket
    #    ve icerik birlikte gider. stdlib yoluyla ayni.
    for tag in soup.find_all(list(RAW_TEXT_TAGS)):
        tag.decompose()

    # 1b) <style> bloklari ve stil sayfasi baglantilari: izin verildiyse
    #     KORU (CSS temizlenerek), izin yoksa icerikleriyle birlikte atilir.
    if allow_style:
        for tag in soup.find_all('style'):
            css = tag.string or tag.get_text() or ''
            tag.clear()
            tag.append(NavigableString(
                nötrleştir_gizleme(scope_css(temizle_css(css)))
            ))

        for tag in soup.find_all('link'):
            rel = (tag.get('rel') or [''])[0].strip().lower() if isinstance(
                tag.get('rel'), list
            ) else (tag.get('rel') or '').strip().lower()
            href = (tag.get('href') or '').strip()
            izinli = (
                rel == 'stylesheet'
                and href.lower().startswith('https://')
                and any(
                    href.startswith(host + '/')
                    for host in ALLOWED_STYLESHEET_HOSTS
                )
            )
            if not izinli:
                tag.decompose()
    else:
        for tag in soup.find_all('style'):
            tag.decompose()
        for tag in soup.find_all('link'):
            tag.decompose()

    # 2) Sayfa kabugu etiketleri (html/body/head): etiket gider, icerik kalir.
    #    `<head>` ICINDEKI `<style>` blogu yazarin CSS'i oldugu icin korunur —
    #    onceki surumde `<head>` `decompose` edildigi ve yazarin CSS'i kayboluyordu.
    for etiket in ('html', 'body', 'head'):
        for tag in soup.find_all(etiket):
            tag.unwrap()

    # 3) Allowlist disi diger etiketler: etiket gider, icerik korunur.
    #    (stdlib yolunun `ALLOWED_TAGS` beyaz listesiyle ayni sonuc.)
    for tag in list(soup.find_all(True)):
        ad = (tag.name or '').lower()
        if ad in ALLOWED_TAGS:
            continue
        if ad in ('style', 'link') and allow_style:
            continue
        tag.unwrap()

    # 4) Ozellik beyaz listesi (stdlib yoluyla AYNI fonksiyon).
    for tag in soup.find_all(True):
        ham_ozellikler = []
        for ad, deger in tag.attrs.items():
            if isinstance(deger, (list, tuple)):
                # bs4 coklu degerli ozellikleri (class, rel ...) liste olarak
                # tutar -> stdlib ile ayni olmasi icin tek metne cevrilir.
                deger = ' '.join(str(d) for d in deger)
            ham_ozellikler.append((ad, deger))
        ozellikler = filtrele_ozellikleri(
            (tag.name or '').lower(),
            ham_ozellikler,
            allow_ids=allow_ids,
        )
        tag.attrs.clear()
        for ad, deger in ozellikler:
            tag.attrs[ad] = deger

    return str(soup)
