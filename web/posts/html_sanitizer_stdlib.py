"""Standart kütüphane tabanlı HTML temizleyici (bs4 bağımlılığı olmadan).

Neden var?

Deploy akışı yalnızca **dosyaları** sunucuya gönderir; sunucudaki Python sanal
ortamını güncellemez. Bu yüzden `requirements.txt`'e eklenen bir paket
(``beautifulsoup4``) sunucuda kurulu olmayınca:

    ModuleNotFoundError: No module named 'bs4'
    → Passenger: "Incomplete response received from application" (HTTP 502)

Bu modül, BeautifulSoup **kurulu değilken** de çalışan bir yedek
(allowlist) temizleyicidir. Böylece:

* Site 502 vermek yerine içeriği **doğru** gösterir.
* WEB deposu, sunucuda hiçbir şey kurulmadan çalışır.
* XSS koruması bs4'ün seviyesindedir: yalnızca **beyaz liste**deki
  etiket/öznitelikler korunur, gerisi atılır veya kaçırılır.

Güvenlik modeli
----------------
* **Allowlist**: sadece izin verilen etiketler üretilir. ``script``/``style``
  gibi "raw text" etiketleri ETİKETİYLE BİRLİKTE içeriği de atılır.
* Metin içeriği daima ``html.escape`` ile kaçırılır → hiçbir zaman
  yorum/etiket olarak yorumlanamaz.
* Öznitelik adları beyaz listede; değerleri tırnaklanıp kaçırılır.
* URL özniteliklerinde yalnızca ``http``/``https``/``mailto``/``tel`` ve
  görel yollar kabul edilir; ``javascript:``/``vbscript:``/``data:`` reddedilir
  (görsel ``data:image/...`` hariç).
* ``style`` özniteliğinde ``url(``/``expression(``/``behavior:`` temizlenir
  (CKEditor formatlaması bu yüzden ``style``ı kullanıyor).
* ``id``/``name`` öznitelikleri **atılır** (DOM clobbering koruması).
* ``target="_blank"`` linklerine otomatik ``rel="noopener noreferrer"``.

BeautifulSoup kuruluysa o yol kullanılır (daha sağlam bir HTML5 ayrıştırıcıdır);
her iki yolun davranışı ``posts/tests_emergency_mode.py`` içinde
**diferansiyel test** ile karşılaştırılır.
"""

from __future__ import annotations

import html as html_lib
import logging
import re
from html.parser import HTMLParser

logger = logging.getLogger(__name__)

# --- Beyaz liste -----------------------------------------------------------

ALLOWED_TAGS = frozenset({
    'a', 'abbr', 'article', 'aside', 'b', 'blockquote', 'br', 'caption',
    'cite', 'code', 'col', 'colgroup', 'dd', 'del', 'details', 'div', 'dl',
    'dt', 'em', 'figcaption', 'figure', 'footer', 'h1', 'h2', 'h3', 'h4', 'h5',
    'h6', 'header', 'hr', 'i', 'img', 'ins', 'kbd', 'li', 'mark', 'nav', 'ol',
    'p', 'pre', 'q', 's', 'samp', 'section', 'small', 'span', 'strong', 'sub',
    'summary', 'sup', 'table', 'tbody', 'td', 'tfoot', 'th', 'thead', 'time',
    'tr', 'u', 'ul', 'var', 'wbr',
})

# Etiket korunur ama BASKA bir etikete donusturulur.
#
# `<main>` ic ice olmamalidir (site kabugu `base.html` icinde zaten bir <main>
# iceriyor). Yazarin sayfa kopyasindaki `<main class="layout">` bu yuzden
# `<div class="layout">` olur: class kancasi korunur, HTML gecerli kalir.
TAG_DONUSUMU = {
    'main': 'div',
}

# Kapanış etiketi olmayanlar.
VOID_TAGS = frozenset({'br', 'col', 'hr', 'img', 'link', 'wbr'})

# İçeriği de ETİKETİYLE birlikte atılması gereken "raw text" etiketleri.
# Bunlar tarayıcıda metin değil kod olarak yorumlanır; etiketi atılıp içeriği
# korunursa kod metin olarak görünür (güvenlik açığı değil ama istenmez).
RAW_TEXT_TAGS = frozenset({
    'script', 'textarea', 'title', 'xmp', 'iframe', 'noembed',
    'noframes', 'noscript', 'plaintext',
})

# <style> etiketi: icerigi CSS'tir, kaçırılmaz. Yalnizca superuser'a ait
# icerikte (makale/haber) izin verilir; duzenli kullanici "soru" iceriginde
# CSS ile sahte giris formu overlay'i yapabilirdi (CSS/phishing).
STYLE_TAG = 'style'

# <link rel="stylesheet"> yalnizca bu host'lardan kabul edilir (CSP'nin
# style-src listesiyle ayni). Diger link'ler (icon, canonical, preconnect)
# icerik icinde anlamsiz ve gereksiz.
ALLOWED_STYLESHEET_HOSTS = frozenset({
    'https://cdn.jsdelivr.net',
    'https://fonts.googleapis.com',
})


def _stylesheet_link_mi(ozellikler) -> bool:
    """Bu <link> etiketi izinli bir stil sayfasi mi?"""
    degerler = {ad: deger for ad, deger in ozellikler}
    rel = (degerler.get('rel') or '').strip().lower()
    if rel != 'stylesheet':
        return False
    href = (degerler.get('href') or '').strip()
    if not href.lower().startswith('https://'):
        return False
    for host in ALLOWED_STYLESHEET_HOSTS:
        if href.startswith(host + '/'):
            return True
    return False

# Her etikette izin verilen ek öznitelikler.
GLOBAL_ATTRS = frozenset({'class', 'style', 'lang', 'dir', 'title'})

TAG_ATTRS = {
    'a': frozenset({'href', 'target', 'rel', 'download'}),
    'link': frozenset({'rel', 'href', 'type', 'media'}),
    'img': frozenset({
        'src', 'alt', 'width', 'height', 'loading', 'decoding', 'srcset',
        'sizes',
    }),
    'td': frozenset({'colspan', 'rowspan', 'headers', 'scope', 'abbr'}),
    'th': frozenset({'colspan', 'rowspan', 'headers', 'scope', 'abbr'}),
    'col': frozenset({'span', 'width'}),
    'colgroup': frozenset({'span'}),
    'time': frozenset({'datetime'}),
    'ol': frozenset({'start', 'reversed', 'type'}),
    'li': frozenset({'value'}),
    'details': frozenset({'open'}),
    'blockquote': frozenset({'cite'}),
    'q': frozenset({'cite'}),
    'del': frozenset({'cite', 'datetime'}),
    'ins': frozenset({'cite', 'datetime'}),
}

# URL öznitelikleri — şema kontrolü uygulanır.
URL_ATTRS = frozenset({
    'href', 'src', 'srcset', 'cite', 'action', 'formaction', 'poster',
    'background', 'longdesc', 'xlink:href', 'data',
})

SAFE_URL_SCHEMES = frozenset({'http', 'https', 'mailto', 'tel'})

# Boolean oznitellikler: degeri olmayan, sadece varligi anlamli olanlar.
# Bunlar `open` gibi yazilir (bs4 ile ayni bicim).
BOOLEAN_ATTRS = frozenset({
    'open', 'reversed', 'async', 'defer', 'checked', 'disabled', 'selected',
    'readonly', 'required', 'multiple', 'novalidate', 'autofocus',
    'controls', 'loop', 'muted', 'default', 'ismap', 'noresize',
})

_DATA_IMAGE_RE = re.compile(
    r'^data:image/(png|jpe?g|gif|webp|avif);base64,', re.IGNORECASE
)

# --- id (anchor) korumasi --------------------------------------------------
#
# Icindekiler (TOC) baglantilari `href="#ozet"` + `<h2 id="ozet">` ile calisir.
# id'ler tamamen atilirsa bu baglantilar OLMEZ ve sayfa ici gezinme kirilir.
#
# Ama `id` DOM clobbering icin risklidir: sayfanin JS'i `window.<ad>` ile
# erisirse, saldirganin `<div id="search">` elemani o ozelligi gizleyebilir.
# Bu yuzden:
#   * id sadece GUVENILIR icerikte korunur (superuser'in makalesi — ayni
#     guven seviyesi `<style>` icin de gecerli),
#   * sayfanin global nesneleriyle cakisan isimler her zaman reddedilir.
TEHLIKELI_ID_ADLARI = frozenset({
    # window / global nesneler
    'window', 'document', 'top', 'self', 'parent', 'frames', 'length', 'name',
    'location', 'history', 'navigator', 'screen', 'origin', 'status', 'event',
    'alert', 'confirm', 'prompt', 'print', 'open', 'close', 'focus', 'blur',
    'fetch', 'eval', 'console', 'customelements', 'localstorage',
    'sessionstorage', 'indexeddb', 'crypto', 'performance', 'caches',
    'webkit', 'chrome', 'safari', 'opera', 'firefox',
    # prototype zinciri
    '__proto__', 'prototype', 'constructor',
    # sayfanin kendi elemanlari (form gonderimi / coklu form)
    'body', 'head', 'title', 'form', 'action', 'submit', 'reset', 'button',
    'input', 'select', 'option', 'textarea', 'label', 'fieldset', 'legend',
    'details', 'summary', 'dialog', 'menu', 'template', 'slot', 'object',
    'embed', 'iframe', 'base', 'image', 'link', 'meta', 'style', 'script',
    'main', 'section', 'article', 'header', 'footer', 'nav', 'aside', 'div',
    'span', 'p', 'a', 'br', 'hr', 'img', 'ul', 'ol', 'li', 'table', 'thead',
    'tbody', 'tfoot', 'tr', 'td', 'th', 'caption', 'col', 'colgroup',
    'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'strong', 'em', 'b', 'i', 'u', 's',
    'code', 'pre', 'small', 'sub', 'sup', 'blockquote', 'figure',
    'figcaption', 'dl', 'dt', 'dd', 'mark', 'ins', 'del', 's', 'q', 'cite',
    'abbr', 'kbd', 'samp', 'var', 'wbr', 'time', 'data', 'ruby', 'rt', 'rp',
})

_ID_DESEN = re.compile(r'^[A-Za-z][A-Za-z0-9_:.\-]*$')


def _id_guvenli_mi(deger: str) -> bool:
    """Bu `id` degeri sayfada guvenle kullanilabilir mi?

    Kural:
      * HTML `id` soz dizimi (bosluk/ozel karakter icermemeli)
      * global nesne adlariyla cakismamali (DOM clobbering)
      * `name`/`id` ayni anda kullanilmamali (cakisma karisikligi)
    """
    if not deger:
        return False
    temiz = deger.strip()
    if not _ID_DESEN.match(temiz):
        return False
    if temiz.lower() in TEHLIKELI_ID_ADLARI:
        return False
    return True

_SCHEME_RE = re.compile(r'^\s*([a-zA-Z][a-zA-Z0-9+.\-]*)\s*:')
_DANGEROUS_STYLE_RE = re.compile(
    r'(expression\s*\(|url\s*\(|behavior\s*:|-moz-binding|javascript\s*:|vbscript\s*:)',
    re.IGNORECASE,
)

# <style> icerigi icin: @import (dis CSS yukleme) ve </style (erken kapatma)
# engellenir. Normal CSS kurallari (yazarin ozel stilleri) korunur.
_CSS_IMPORT_RE = re.compile(r'@import[^;]*;?', re.IGNORECASE)
_CSS_CLOSE_RE = re.compile(r'</\s*style', re.IGNORECASE)


def temizle_css(css: str) -> str:
    """<style> icerigindeki tehlikeli CSS parcalarini temizler.

    Korunan: normal CSS kurallari (yazarin makale icin yazdigi ozel stiller).
    Engellenen:
      * @import  -> dis CSS dosyasi yukleme (takip/veri sizdirma)
      * </style  -> stil blogunun erken kapatilmasi (etiket enjeksiyonu)
    """
    if not css:
        return ''
    css = _CSS_IMPORT_RE.sub('', css)
    css = _CSS_CLOSE_RE.sub('', css)
    return css


# --- CSS SCOPING ------------------------------------------------------------
#
# Neden gerekli?
#
# Yazarin makalesi bazen TAM BIR SAYFANIN kopyasi olarak kaydedilir; o sayfanin
# kendi CSS'i gelir. O CSS'te `*`, `html`, `body`, `.reading-progress
# { position: fixed; z-index: 9999 }` gibi GLOBAL kurallar vardir. Bunlar
# icerik alaninda degil, TUM SAYFADA uygulanir ve sitenin duzenini bozar,
# bazi sayfalarda icerigi tamamen gorunmez yapar.
#
# Cozum: her seciciyi icerik kapsamiyla one eklemek (CSS scoping).
#   *        -> .icerik-metni *
#   html    -> .icerik-metni html      (icerde eslesme yok, zararsiz)
#   body    -> .icerik-metni body      (zararsiz)
#   :root   -> .icerik-metni            (CSS degiskenleri kapsamda tanimlanir)
#   .container -> .icerik-metni .container
#
# Boylece yazarin stili YALNIZCA makale iceriginde gecerli olur; site
# kabugu (nav, header, yorumlar, footer) kendi CSS'ini korur.
SCOPE_SELECTOR = '.icerik-metni'

_CSS_COMMENT_RE = re.compile(r'/\*.*?\*/', re.S)
_AT_RULE_WITH_BODY = frozenset({
    '@media', '@supports', '@container', '@layer', '@document', '@scope',
})


def _split_selectors(text: str):
    """Virgulle ayir; ama parantez icindeki virgulleri koru."""
    parcalar = []
    derinlik = 0
    tampon = []
    for ch in text:
        if ch in '([':
            derinlik += 1
        elif ch in ')]':
            derinlik -= 1
        if ch == ',' and derinlik == 0:
            parcalar.append(''.join(tampon))
            tampon = []
        else:
            tampon.append(ch)
    if tampon:
        parcalar.append(''.join(tampon))
    return parcalar


def _scope_selectors(selector_text: str, scope: str) -> str:
    """Secici listesini kapsamla."""
    sonuc = []
    for secici in _split_selectors(selector_text):
        secici = secici.strip()
        if not secici:
            continue
        if secici.startswith('@'):
            sonuc.append(secici)
            continue
        # Zaten scope'lanmis olabilir (hem kayit hem renderda scope'lariz) —
        # islem idempotent olmali.
        if secici == scope or secici.startswith(scope + ' '):
            sonuc.append(secici)
            continue
        # :root -> kapsam itself (CSS degiskenleri burada tanimlanir ve
        # alt elemanlara miras kalir)
        if secici == ':root':
            sonuc.append(scope)
            continue
        if secici.startswith(':root '):
            kalan = secici[len(':root'):].strip()
            sonuc.append(f'{scope} {kalan}' if kalan else scope)
            continue
        sonuc.append(f'{scope} {secici}')
    return ', '.join(sonuc) if sonuc else scope


def scope_css(css: str, scope: str = SCOPE_SELECTOR) -> str:
    """CSS'i verilen kapsamla sinirlandirir (global kurallari etkisiz kilar).

    @media / @supports gibi govdesi olan at-rule'larin icine de girer.
    @font-face / @keyframes / @import gibi secicisi olmayanlar oldugu gibi kalir.
    """
    if not css:
        return ''
    css = _CSS_COMMENT_RE.sub('', css)

    cikti = []
    i = 0
    n = len(css)
    while i < n:
        j = css.find('{', i)
        if j == -1:
            cikti.append(css[i:])
            break
        prelude = css[i:j]

        # Govdesiz ifadeler (@import ...;) prelude'un basinda olabilir.
        prefix = ''
        noktali = prelude.rfind(';')
        if noktali != -1:
            prefix = prelude[:noktali + 1]
            prelude = prelude[noktali + 1:]

        # Govdeyi bul (tirnak icindeki parantezler sayilir)
        derinlik = 1
        k = j + 1
        tirnak = None
        while k < n and derinlik:
            ch = css[k]
            if tirnak:
                if ch == tirnak:
                    tirnak = None
            elif ch in '"\'':
                tirnak = ch
            elif ch == '{':
                derinlik += 1
            elif ch == '}':
                derinlik -= 1
            k += 1
        govde = css[j + 1:k - 1]

        temizlenmis = prelude.strip()
        if temizlenmis.startswith('@'):
            ad = temizlenmis.split()[0].lower()
            if ad in _AT_RULE_WITH_BODY:
                cikti.append(
                    prefix + prelude + '{' + scope_css(govde, scope) + '}'
                )
            else:
                cikti.append(prefix + prelude + '{' + govde + '}')
        else:
            cikti.append(
                prefix + _scope_selectors(temizlenmis, scope) + '{' + govde + '}'
            )
        i = k
    return ''.join(cikti)


# --- Gizlemeyi nötrleştirme ------------------------------------------------
#
# Sorun
# -----
# Yazar sayfasini kopyalarken "scroll reveal" animasyonunun CSS'i de gelir:
#
#     .reveal { opacity: 0; transform: translateY(20px); }
#     .reveal.is-visible { opacity: 1; transform: translateY(0); }
#
# `.is-visible` sinifini ekleyen JavaScript <script> ise sanitizer tarafindan
# ATILIR (XSS korumasi). Sonuc: 35 paragraf `opacity: 0` ile kalir ve makale
# "hic yazi gormuyor" gibi gorunur.
#
# Kural
# -----
# Bir icerik blogunda JS olmadan geri dondurulemeyen gizleme kurallari
# nötrleştirilir: `opacity: 0`, `visibility: hidden`, `display: none`,
# `font-size: 0`, `text-indent: -9999px`, `clip: rect(...)`, `max-height: 0`.
#
# Istisnalar (dokunulmaz):
#   * `@media print` icindeki kurallar (yazdirmada gizlemek normaldir)
#   * yalnizca sözde-öğe (`::before`/`::after`) hedefleyen kurallar — onlar
#     dekoratif (gradient bar, ikon) ve icerigi gizleyemez
#   * `@keyframes` govdeleri (animasyon kendi kendine calisir, JS'e bagli degil)
#
# Gerekce: icerik blogunda JS yoktur. JS ile gosterilen bir ogeyi gizleyen CSS
# kalici olarak gizlenmis demektir -> okuyucu icerigi kaybeder. Buna karsi,
# yanlis pozitif maliyeti yalnizca kozmetiktir (dekoratif bir oge gorunur).

_AT_RULE_KORUNUR = frozenset({
    '@keyframes', '@font-face', '@page', '@property', '@counter-style',
    '@font-feature-values', '@viewport',
})

_SOZDE_OGE_DESEN = re.compile(r'::[a-z-]+', re.IGNORECASE)


def _sadece_sozde_oge(secici: str) -> bool:
    """Bu secici yalnizca bir sözde-öğeyi hedefliyor mu? (`X::before`)"""
    parcalar = re.split(r'\s*[>+~]\s*|\s+', secici.strip())
    son = parcalar[-1] if parcalar else ''
    return bool(_SOZDE_OGE_DESEN.search(son))


def _css_govde_al(css: str, baslangic: int):
    """`{` ile baslayan govdeyi ve govdenin bittigi indeksi dondurur."""
    n = len(css)
    derinlik = 1
    k = baslangic
    tirnak = None
    while k < n and derinlik:
        ch = css[k]
        if tirnak:
            if ch == tirnak:
                tirnak = None
        elif ch in '"\'':
            tirnak = ch
        elif ch == '{':
            derinlik += 1
        elif ch == '}':
            derinlik -= 1
        k += 1
    return css[baslangic:k - 1], k


def _bildirimlere_ayir(govde: str):
    """CSS bildirim govdesini `(ozellik, deger, ham)` uculusune ayirir."""
    parcalar = []
    tampon = []
    derinlik = 0
    tirnak = None
    for ch in govde:
        if tirnak:
            tampon.append(ch)
            if ch == tirnak:
                tirnak = None
            continue
        if ch in '"\'':
            tirnak = ch
            tampon.append(ch)
            continue
        if ch == '(':
            derinlik += 1
        elif ch == ')':
            derinlik = max(0, derinlik - 1)
        if ch == ';' and derinlik == 0:
            parcalar.append(''.join(tampon))
            tampon = []
            continue
        tampon.append(ch)
    son = ''.join(tampon)
    if son.strip():
        parcalar.append(son)

    sonuc = []
    for ham in parcalar:
        if ':' not in ham:
            sonuc.append(('', '', ham.strip()))
            continue
        ozellik, _, deger = ham.partition(':')
        sonuc.append((ozellik.strip().lower(), deger.strip(), ham.strip()))
    return sonuc


def _gizleme_bildirimi_mi(ozellik: str, deger: str, overflow_gizli: bool,
                          opacity_zero: bool) -> bool:
    """Bu bildirim icerigi gizliyor mu? (gizleme adayi)"""
    d = deger.replace('!important', '').strip().lower()
    if ozellik == 'opacity':
        return bool(re.fullmatch(r'0(?:\.0+)?', d))
    if ozellik == 'visibility':
        return d == 'hidden'
    if ozellik == 'display':
        return d == 'none'
    if ozellik == 'font-size':
        return bool(re.fullmatch(r'0(?:\.0+)?(?:px|pt|em|rem|%)?', d))
    if ozellik == 'text-indent':
        return bool(re.match(r'-\d{3,}', d))
    if ozellik == 'clip':
        return d.startswith('rect')
    if ozellik == 'max-height':
        return bool(re.fullmatch(r'0(?:px|em|rem|%)?', d))
    if ozellik == 'height':
        return overflow_gizli and bool(re.fullmatch(r'0(?:px|em|rem|%)?', d))
    if ozellik == 'transform' and opacity_zero:
        # "reveal" kurali: opacity giderilince konum kaymasi olmasin.
        return bool(re.search(r'translate|scale', d))
    return False


def _nötrleştir_govde(govde: str) -> str:
    """Bir kural govdesinden gizleme bildirimlerini cikarir."""
    parcalar = _bildirimlere_ayir(govde)
    if not parcalar:
        return govde
    overflow_gizli = any(
        ozellik == 'overflow' and deger.replace('!important', '').strip().lower()
        in ('hidden', 'clip')
        for ozellik, deger, _ in parcalar
    )
    opacity_zero = any(
        ozellik == 'opacity'
        and re.fullmatch(r'0(?:\.0+)?', deger.replace('!important', '').strip())
        for ozellik, deger, _ in parcalar
    )
    kalan = []
    degisti = False
    for ozellik, deger, ham in parcalar:
        if _gizleme_bildirimi_mi(ozellik, deger, overflow_gizli, opacity_zero):
            degisti = True
            continue
        kalan.append(ham)
    if not degisti:
        return govde
    return '; '.join(kalan)


def nötrleştir_gizleme(css: str, print_ici: bool = False) -> str:
    """Icerikte JS'e bagli olarak gizlenen ogeleri gorunur yapar.

    Bkz. modul basligindaki "Gizlemeyi nötrleştirme" bolumu.
    """
    if not css:
        return css
    cikti = []
    i = 0
    n = len(css)
    while i < n:
        j = css.find('{', i)
        if j == -1:
            cikti.append(css[i:])
            break
        prelude = css[i:j]
        govde, k = _css_govde_al(css, j + 1)
        temiz = prelude.strip()
        if temiz.startswith('@'):
            ad = temiz.split()[0].lower()
            if ad in _AT_RULE_KORUNUR:
                cikti.append(prelude + '{' + govde + '}')
            elif ad in _AT_RULE_WITH_BODY:
                alt_print = print_ici or (
                    ad == '@media' and bool(re.search(r'\bprint\b', temiz, re.I))
                )
                cikti.append(
                    prelude + '{' + nötrleştir_gizleme(govde, alt_print) + '}'
                )
            else:
                cikti.append(prelude + '{' + govde + '}')
        else:
            seciciler = [s.strip() for s in _split_selectors(temiz) if s.strip()]
            yeni = govde
            if not print_ici and not all(
                _sadece_sozde_oge(s) for s in seciciler
            ):
                yeni = _nötrleştir_govde(govde)
            cikti.append(prelude + '{' + yeni + '}')
        i = k
    return ''.join(cikti)


def _url_guvenli_mi(deger: str, *, resim_izni: bool = False) -> bool:
    """URL'nin kullanilmasina izin verilip verilmeyecegini belirler."""
    if deger is None:
        return False
    temiz = deger.strip()
    if not temiz:
        return True
    # Göreli yol veya yol parçası (#anchor, /yol, yol) -> guvenli.
    if temiz.startswith(('/', '#', '?')):
        return True
    # Protokol-göreli (//ornek.com) -> guvenli.
    if temiz.startswith('//'):
        return True
    eslesme = _SCHEME_RE.match(temiz)
    if eslesme:
        sema = eslesme.group(1).lower()
        if sema == 'data':
            return bool(resim_izni and _DATA_IMAGE_RE.match(temiz))
        return sema in SAFE_URL_SCHEMES
    # Sema yok (goreli yol) -> guvenli.
    return True


def _style_temizle(deger: str) -> str:
    """CSS değerinden tehlikeli yapıları çıkarır."""
    if not deger:
        return ''
    if _DANGEROUS_STYLE_RE.search(deger):
        # Tehlikeli bir şey varsa style'ı tamamen düşür (kısmi temizlik
        # kırılgan olurdu).
        return ''
    return deger


def filtrele_ozellikleri(etiket, attrs, allow_ids: bool = False):
    """Ortak öznitelik beyaz listesi filtresi.

    **bs4 yolu ve stdlib yolu bu fonksiyonu kullanır** — böylece iki yol
    birebir aynı HTML üretir. (Ayrışma prodüksiyonda hataya yol açmıştı:
    sunucuda `bs4` kurulu olmadığı için stdlib yolu çalışıyordu, testler ise
    bs4 yolunu doğruluyordu.)

    Kurallar:
      * yalnızca beyaz listedeki öznitelikler (ayrıca `data-*` / `aria-*`),
      * `name` her zaman atılır, `id` yalnızca `allow_ids` ve güvenli ise,
      * `style` içindeki tehlikeli yapılar düşürülür,
      * URL özniteliklerinde yalnızca güvenli şemalar,
      * çıktı **alfabetik sıralıdır** (bs4 ile aynı biçim).
    """
    izinli = GLOBAL_ATTRS | TAG_ATTRS.get(etiket, frozenset())
    if allow_ids:
        izinli = izinli | {'id'}
    sonuc = []
    for ad, deger in attrs:
        ad = (ad or '').lower()
        if ad not in izinli:
            # `data-*` / `aria-*` güvenlidir (DOM clobbering riski yoktur) ve
            # sitenin JS'i (Bootstrap, CKEditor) bunları kullanır.
            if not ad.startswith(('data-', 'aria-')):
                continue
        # id / name -> DOM clobbering koruması
        if ad == 'name':
            continue
        if ad == 'id' and not _id_guvenli_mi(deger or ''):
            continue
        if deger is None:
            deger = ''
        if ad == 'style':
            deger = _style_temizle(deger)
            if not deger:
                continue
        if ad in URL_ATTRS:
            resim_izni = ad in ('src', 'srcset', 'poster', 'background')
            if not _url_guvenli_mi(deger, resim_izni=resim_izni):
                continue
        sonuc.append((ad, deger))

    # `target="_blank"` linklere otomatik `rel="noopener noreferrer"`.
    if etiket == 'a':
        degerler = dict(sonuc)
        if degerler.get('target', '').lower() == '_blank':
            rel = degerler.get('rel', '')
            if 'noopener' not in rel.lower():
                yeni_rel = (rel + ' noopener noreferrer').strip()
                sonuc = [
                    (ad, yeni_rel if ad == 'rel' else deger)
                    for ad, deger in sonuc
                ]
                if not any(ad == 'rel' for ad, _ in sonuc):
                    sonuc.append(('rel', 'noopener noreferrer'))

    # bs4 öznitelikleri alfabetik sıralar -> aynı biçim.
    sonuc.sort(key=lambda cift: cift[0])
    return sonuc


class _AllowlistTemizleyici(HTMLParser):
    """Tokenları gezip yalnızca beyaz listedekileri üreten temizleyici."""

    def __init__(self, allow_style: bool = False, allow_ids: bool = False):
        super().__init__(convert_charrefs=True)
        self.cikti = []
        self._atlanan_derinlik = 0
        self._atlanan_etiket = None
        self._style_iceriginde = False
        self._allow_style = allow_style
        self._allow_ids = allow_ids

    # -- yardimcilar --

    def _ozellikleri_suz(self, etiket, attrs):
        return filtrele_ozellikleri(
            etiket, attrs, allow_ids=self._allow_ids
        )

    def _ozellik_metnini_uret(self, etiket, ozellikler):
        """Oznitelikleri HTML olarak yaz.

        Boolean oznitelikler degeri bos ise `ad=""` biciminde yazilir
        (`<details open="">`) — bs4 ile ayni bicim olur.
        """
        parcalar = []
        for ad, deger in ozellikler:
            if ad in BOOLEAN_ATTRS and not deger:
                parcalar.append(f' {ad}=""')
            else:
                parcalar.append(f' {ad}="{html_lib.escape(deger, quote=True)}"')
        return ''.join(parcalar)

    # -- HTMLParser arayuzu --

    def handle_starttag(self, etiket, attrs):
        etiket = etiket.lower()

        if self._style_iceriginde:
            # <style> icinde baska etiket varsa (CSS icinde nadiren olur) onu da
            # atiyoruz; CSS metni olarak kalir.
            return

        if self._atlanan_derinlik:
            # Atlanan etiketin içindeyiz: içerik de atlanır.
            if etiket not in VOID_TAGS:
                self._atlanan_derinlik += 1
            return

        if etiket == STYLE_TAG:
            if self._allow_style:
                self._style_iceriginde = True
                self.cikti.append('<style>')
            elif STYLE_TAG not in VOID_TAGS:
                # Izin yok: etiket ve icerigi birlikte atilir.
                self._atlanan_derinlik = 1
                self._atlanan_etiket = STYLE_TAG
            return

        if etiket == 'link':
            # Yalnizca izinli hostlardan stil sayfasi; digerleri atilir.
            if self._allow_style:
                ozellikler = self._ozellikleri_suz(etiket, attrs)
                if _stylesheet_link_mi(ozellikler):
                    self.cikti.append(
                        f'<link{self._ozellik_metnini_uret(etiket, ozellikler)}/>'
                    )
            return

        if etiket in RAW_TEXT_TAGS:
            if etiket not in VOID_TAGS:
                self._atlanan_derinlik = 1
                self._atlanan_etiket = etiket
            return

        # `<main>` ic ice olmamali -> `<div>`'e donusturulur (class korunur).
        etiket = TAG_DONUSUMU.get(etiket, etiket)

        if etiket not in ALLOWED_TAGS:
            # Beyaz listede yok: ETİKET atılır, metin içeriği korunur.
            return

        ozellikler = self._ozellikleri_suz(etiket, attrs)
        parcalar = self._ozellik_metnini_uret(etiket, ozellikler)

        self.cikti.append(f'<{etiket}{parcalar}/>' if etiket in VOID_TAGS
                          else f'<{etiket}{parcalar}>')

    def handle_startendtag(self, etiket, attrs):
        etiket = etiket.lower()
        if self._atlanan_derinlik:
            return
        etiket = TAG_DONUSUMU.get(etiket, etiket)
        if etiket in RAW_TEXT_TAGS or etiket not in ALLOWED_TAGS:
            return
        ozellikler = self._ozellikleri_suz(etiket, attrs)
        parcalar = self._ozellik_metnini_uret(etiket, ozellikler)
        self.cikti.append(f'<{etiket}{parcalar}/>')

    def handle_endtag(self, etiket):
        etiket = etiket.lower()

        if self._style_iceriginde:
            if etiket == STYLE_TAG:
                self._style_iceriginde = False
                self.cikti.append('</style>')
            return

        if self._atlanan_derinlik:
            if etiket == self._atlanan_etiket:
                self._atlanan_derinlik = 0
                self._atlanan_etiket = None
            elif etiket not in VOID_TAGS:
                self._atlanan_derinlik = max(0, self._atlanan_derinlik - 1)
            return

        etiket = TAG_DONUSUMU.get(etiket, etiket)
        if etiket in ALLOWED_TAGS and etiket not in VOID_TAGS:
            self.cikti.append(f'</{etiket}>')

    def handle_data(self, veri):
        if self._style_iceriginde:
            # CSS metni — kaçırılmaz (kaçırılırsa CSS bozulur), sadece
            # tehlikeli parçalar temizlenir VE kapsama alınır.
            #
            # Kapsama alma şart: yapıştırılan sayfanın CSS'i `*`, `html`,
            # `body` gibi GLOBAL kurallar içerir. Kapsamasız uygulanırsa
            # sitenin tüm düzeni bozulur (bazı sayfalarda içerik tamamen
            # görünmez olur).
            #
            # Ayrica JS'e bagli gizlemeler nötrleştirilir: `.reveal
            # { opacity: 0 }` kurali, `.is-visible` ekleyen script atildigi
            # icin icerigi kalici gizliyordu.
            if veri:
                self.cikti.append(
                    nötrleştir_gizleme(scope_css(temizle_css(veri)))
                )
            return
        if self._atlanan_derinlik:
            return
        if not veri:
            return
        self.cikti.append(html_lib.escape(veri, quote=False))

    # Yorum, doctype, PI, CDATA -> atilir.
    def handle_comment(self, veri):
        return

    def handle_decl(self, decl):
        return

    def handle_pi(self, veri):
        return

    def unknown_decl(self, veri):
        return

    def result(self):
        return ''.join(self.cikti)


def sanitize_article_html_stdlib(html: str, allow_style: bool = False,
                                 allow_ids: bool = False) -> str:
    """BeautifulSoup olmadan HTML'i beyaz listeye gore temizler.

    `allow_style=True` ise <style> bloklari KORUNUR (yazarin makale icin
    yazdigi ozel CSS). Yalnizca superuser'a ait icerikte kullanilmalidir:
    duzenli kullanici "soru" iceriginde CSS ile sahte giris formu
    overlay'i yapabilirdi.

    `allow_ids=True` ise `id` ozniteliği korunur (sayfa ici baglantilar /
    Icindekiler). Ayni guven seviyesi gerekir: `id` DOM clobbering icin
    risklidir, bu yuzden yalnizca superuser iceriginde serbest birakilir.
    """
    if not html:
        return html or ''

    temizleyici = _AllowlistTemizleyici(allow_style=allow_style,
                                         allow_ids=allow_ids)
    try:
        temizleyici.feed(html)
        temizleyici.close()
    except Exception:  # pragma: no cover - ayristirma hatasi
        # Hata olursa EN GUVENLI davranis: her seyi kacir.
        logger.exception('HTML temizleme basarisiz; tum icerik kacirildi.')
        return html_lib.escape(html)

    return temizleyici.result()
