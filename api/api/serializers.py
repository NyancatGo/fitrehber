import html as html_lib
import logging
import os
import re
import uuid
from io import BytesIO

from rest_framework import serializers
from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.utils import timezone
from django.utils.text import get_valid_filename
from PIL import Image, UnidentifiedImageError
from bs4 import BeautifulSoup
from decimal import Decimal
from datetime import timedelta
from urllib.parse import urlparse
from .models import (
    Aktivite,
    BUILTIN_ROZET_KEYS,
    Besin,
    BesinAlias,
    BesinPorsiyon,
    GunlukAktivite,
    GunlukBeslenmeSu,
    Kategori,
    Icerik,
    IcerikBegenenler,
    OgunKaydi,
    Profil,
    Rozet,
    YAYIN_DURUMU_YAYINDA,
    Yorum,
    YorumBegenenler,
    rozet_hedefleri,
)

logger = logging.getLogger(__name__)

# Medya URL koku settings'ten gelir (PUBLIC_SITE_BASE_URL, .env override).
# settings yoksa/bos ise canli site adresine duser — eski davranis korunur.
SITE_BASE_URL = (
    getattr(settings, 'PUBLIC_SITE_BASE_URL', '') or 'https://fitrehber.com.tr'
).rstrip('/')
MEDIA_BASE_URL = f'{SITE_BASE_URL}/media/'
MEDIA_PREFIXES = ('ckeditor_resimleri/', 'icerik_resimleri/')
# Geriye uyumluluk: eski testler/araclar bu adi import edebilir. Esikler artik
# DB'den okunur (models.rozet_hedefleri); bu sabit yalnizca varsayilan kopya.
from .models import ROZET_VARSAYILAN_HEDEFLER as ROZET_HEDEFLERI  # noqa: E402,F401
from .html_sanitizer import sanitize_article_html  # noqa: E402


def icerik_web_url(obj):
    """Icerigin web sitesindeki kanonik adresi (mobil paylasim linki).

    Slug varsa SEO dostu /makale/<slug>/ veya /soru/<slug>/ adresi, yoksa
    eski /detay/<id>/ adresi doner (301 ile yenisine yonlenir).
    """
    slug = getattr(obj, 'slug', None)
    if slug:
        prefix = 'soru' if obj.tur == 'soru' else 'makale'
        return f'{SITE_BASE_URL}/{prefix}/{slug}/'
    return f'{SITE_BASE_URL}/detay/{obj.id}/'
AYLAR_TR = {
    1: 'Oca',
    2: 'Sub',
    3: 'Mar',
    4: 'Nis',
    5: 'May',
    6: 'Haz',
    7: 'Tem',
    8: 'Agu',
    9: 'Eyl',
    10: 'Eki',
    11: 'Kas',
    12: 'Ara',
}
CINSIYET_CHOICES = (
    ('E', 'Erkek'),
    ('K', 'Kadın'),
    ('B', 'Belirtmek istemiyorum'),
)

# Onboarding'de kullanicinin kesin olarak secmesi gerekir — 'B' kabul edilmez.
# Mobile ve web onboarding ekranlari da yalniz bu iki secenegi gosterir.
ONBOARDING_CINSIYET_CHOICES = (
    ('E', 'Erkek'),
    ('K', 'Kadın'),
)

# Fitness hedefi seciminde izin verilen sabit liste. Mobile, web ve API
# tek bir kaynaktan ayni stringi kullanir; serbest metin kabul edilmez.
ONBOARDING_GOAL_CHOICES = (
    'Yağ kaybı',
    'Kas kazanımı',
    'Kondisyon ve genel sağlık',
)
ONBOARDING_REQUIRED_FIELDS = ('boy', 'kilo', 'hedef_kilo', 'fitness_hedefi', 'dogum_tarihi')


def _absolute_media_url(value):
    if not value:
        return None

    value = str(value).strip()
    if not value:
        return None

    parsed = urlparse(value)
    if parsed.scheme in ('http', 'https') or value.startswith('//'):
        return value

    if value.startswith('/media/'):
        return f'{SITE_BASE_URL}{value}'

    if value.startswith('media/'):
        return f'{SITE_BASE_URL}/{value}'

    return f'{MEDIA_BASE_URL}{value.lstrip("/")}'


def _absolute_content_url(value):
    if not value:
        return value

    value = str(value).strip()
    parsed = urlparse(value)
    if parsed.scheme or value.startswith('//'):
        return value

    if (
        value.startswith('/media/')
        or value.startswith('media/')
        or value.lstrip('/').startswith(MEDIA_PREFIXES)
    ):
        return _absolute_media_url(value)

    return value


def _clean_article_html(html):
    if not html:
        return ''

    soup = BeautifulSoup(html, 'html.parser')

    for tag in soup.find_all(['script', 'style', 'head', 'meta', 'link']):
        tag.decompose()

    content = soup.find('article') or soup.find('main') or soup.find('body') or soup

    for tag in content.find_all(src=True):
        tag['src'] = _absolute_content_url(tag['src'])

    return content.decode_contents() if content.name else str(content)


# ---------------------------------------------------------------------------
# Mobil blok normalizer
# ---------------------------------------------------------------------------
#
# HTML icerigi mobil uygulamanin native render edebilecegi semantik bloklara
# cevirir. Mobil uygulama bu blok modelini kullanarak Flutter widget'lari
# olusturur — boylece Bootstrap/CSS gibi bagimliliklar mobile sizmaz.
#
# Cikti formati: List[Dict[str, Any]]
#
# Desteklenen blok tipleri:
#   paragraph, lead, heading, figure, quote, list, table, divider,
#   infoBox, raw (fallback)
#
# Tasarim prensipleri:
#   - Tek bir HTML node'u tek bir blok'a karsi gelir
#   - Tanimadigi node icin 'raw' blok dondurur (mobil eski renderer'a duser)
#   - Class sinonimleri toleranslidir: 'lead', 'lead-text', 'lead-paragraph'
#     hepsi 'lead' olarak normalize edilir
#   - Inline HTML (b, strong, em, i, a, br) korunur; sadece blok-seviyesi
#     class'lar ayiklanir
#   - Bos bloklar atilir

_INLINE_TAGS = {'a', 'b', 'strong', 'em', 'i', 'u', 's', 'span', 'br', 'sub',
                'sup', 'code', 'mark', 'small'}

# Container tag'lari: bunlarin icine recurse edilir, child'lari ayri ayri
# block'lara cevirilir. `<p>`, `<h2>`, `<img>` vb. ICINDE recurse edilMEZ —
# onlar tek bir block olarak donulur. Header/footer/main/nav semantik
# HTML5 container'larini da burada tutuyoruz (header sik kullanilir).
_BLOCK_CONTAINER_TAGS = {'div', 'section', 'aside', 'article',
                          'header', 'footer', 'main', 'nav'}

# Class adi pattern -> infoBox tonu
_INFOBOX_PATTERNS = (
    # (substring, tone)
    ('highlight-warn', 'warning'),
    ('warning', 'warning'),
    ('disclaimer', 'warning'),
    ('highlight', 'info'),
    ('quick-facts', 'info'),
    ('facts', 'info'),
    ('toc', 'toc'),
    ('source', 'source'),
    ('final-note', 'success'),
    ('success', 'success'),
    ('box-summary', 'info'),
    ('info-box', 'info'),
    ('intro-note', 'info'),
    ('emphasis', 'info'),
    ('box', 'info'),
)

# Card sinif tanimlari (EXACT class match — substring degil).
# `metric` -> sayisal kart (degeri buyuk gosterilir). `feature` -> baslik+gövde.
#
# ONEMLI: Substring match `'card' in 'article-card'` gibi yanlis pozitif uretir
# (article-card aslinda gövde sarmalayicisi, kart degil). Bu yuzden tam class
# adi kontrolu kullaniyoruz.
_METRIC_CARD_CLASSES = {
    'nutrition-card', 'metric-card', 'stat-card', 'fact-card',
    'data-card',
}
_FEATURE_CARD_CLASSES = {
    'benefit-card', 'recipe-card', 'feature-card', 'tip-card',
    'step-card', 'usage-card', 'highlight-card', 'info-card',
    'card', 'info-item',  # Bootstrap .card ve standart info-item
    'fraction-item',  # Whey makalesi: baslik + uzun aciklama
}

# Section-head pattern: webde <div class="section-head"> +
#   <span class="section-num">N</span> + <h2 class="section-title">...</h2>
# Bootstrap layout sayilmaz, kart degil, infoBox degil — kendi blok tipinde
# (sectionHead) numaralı badge + başlık olarak render edilir.
_SECTION_HEAD_CLASS = 'section-head'

# Bootstrap layout sarmalayicilari (semantigi yok, seffaf gecilmeli).
_LAYOUT_CLASS_EXACT = {'row', 'col', 'container', 'container-fluid'}
_LAYOUT_CLASS_PREFIXES = ('col-', 'g-', 'gx-', 'gy-',
                           'd-flex', 'd-grid', 'd-block',
                           'flex-', 'justify-content', 'align-items',
                           'mx-', 'my-', 'mt-', 'mb-', 'ms-', 'me-',
                           'px-', 'py-', 'pt-', 'pb-', 'ps-', 'pe-',
                           'p-', 'm-', 'w-', 'h-')


def _classes(node):
    cls = node.get('class') if hasattr(node, 'get') else None
    if not cls:
        return []
    if isinstance(cls, str):
        return cls.split()
    return list(cls)


def _has_class_match(classes, needle):
    needle = needle.lower()
    for c in classes:
        if needle in c.lower():
            return True
    return False


def _infobox_tone(classes):
    """Class listesinden infoBox tonunu cikarir. Yoksa None."""
    joined = ' '.join(c.lower() for c in classes)
    for pattern, tone in _INFOBOX_PATTERNS:
        if pattern in joined:
            return tone
    return None


def _inline_html(node):
    """Bir node'un icindeki inline HTML'i string olarak dondurur (b/i/a/br vs.)."""
    if isinstance(node, str):
        return html_lib.escape(node)
    parts = []
    for child in node.children:
        if isinstance(child, str):
            parts.append(html_lib.escape(str(child)))
        elif child.name in _INLINE_TAGS:
            # href absolutize for <a>
            if child.name == 'a' and child.get('href'):
                child['href'] = _absolute_content_url(child['href'])
            parts.append(str(child))
        else:
            # Tanimadigimiz inline → metnini al
            parts.append(html_lib.escape(child.get_text(' ', strip=True)))
    return ''.join(parts).strip()


def _plain_text(node):
    if isinstance(node, str):
        return str(node).strip()
    return node.get_text(' ', strip=True)


def _block_from_paragraph(node, is_lead=False):
    inner = _inline_html(node)
    text = _plain_text(node)
    if not text:
        return None
    return {
        'type': 'lead' if is_lead else 'paragraph',
        'text': text,
        'html': inner,
    }


def _block_from_heading(node):
    level = int(node.name[1])  # h2 -> 2
    text = _plain_text(node)
    if not text:
        return None
    return {
        'type': 'heading',
        'level': max(2, min(level, 4)),  # 2..4 aralığında
        'text': text,
    }


def _block_from_figure(node):
    img = node.find('img') if node.name != 'img' else node
    if not img or not img.get('src'):
        return None
    src = _absolute_content_url(img.get('src'))
    alt = (img.get('alt') or '').strip()
    caption_tag = node.find('figcaption') if node.name == 'figure' else None
    caption = _plain_text(caption_tag) if caption_tag else ''
    block = {
        'type': 'figure',
        'src': src,
        'alt': alt,
        'caption': caption,
    }
    # img width/height attribute varsa aspectRatio = w/h hesapla.
    # Mobil tarafta AspectRatio widget'i ile yer ayirilir, boylece resim
    # yuklenene kadar layout sicramaz. '100%' / 'auto' gibi non-numeric
    # degerler veya tek boyut varsa atla — mobile fallback'e duser.
    try:
        w = int(img.get('width') or 0)
        h = int(img.get('height') or 0)
        if w > 0 and h > 0:
            block['aspectRatio'] = round(w / h, 4)
    except (TypeError, ValueError):
        pass
    return block


def _block_from_quote(node):
    cite = ''
    cite_tag = node.find('cite')
    if cite_tag:
        cite = _plain_text(cite_tag)
        cite_tag.extract()
    text = _plain_text(node)
    inner = _inline_html(node)
    if not text:
        return None
    return {
        'type': 'quote',
        'text': text,
        'html': inner,
        'cite': cite,
    }


def _block_from_list(node):
    ordered = node.name == 'ol'
    items = []
    for li in node.find_all('li', recursive=False):
        text = _plain_text(li)
        if text:
            items.append({
                'text': text,
                'html': _inline_html(li),
            })
    if not items:
        return None
    return {
        'type': 'list',
        'ordered': ordered,
        'items': items,
    }


def _block_from_table(node):
    rows = []
    for tr in node.find_all('tr'):
        cells = []
        for cell in tr.find_all(['th', 'td']):
            cells.append({
                'header': cell.name == 'th',
                'text': _plain_text(cell),
                'html': _inline_html(cell),
            })
        if cells:
            rows.append(cells)
    if not rows:
        return None
    return {
        'type': 'table',
        'rows': rows,
    }


_TITLE_HINT_TOKENS = ('title', 'heading', 'box-title', 'card-title',
                       'header', 'label-title')


def _find_infobox_title(node):
    """InfoBox node'unda baslik rolundeki tag'i bulur.

    Sira:
      1) h2-h6 (klasik)
      2) Class'i title/heading/box-title iceren strong/b/div/span
      3) Ilk content child'i bir <strong> ise (highlight box pattern:
         "<strong>Temel nokta:</strong> kalan metin...")"""
    h = node.find(['h2', 'h3', 'h4', 'h5', 'h6'], recursive=True)
    if h:
        return h
    for cand in node.find_all(['strong', 'b', 'div', 'span'], recursive=True):
        classes = ' '.join(cand.get('class') or []).lower() if hasattr(cand, 'get') else ''
        if any(tok in classes for tok in _TITLE_HINT_TOKENS):
            return cand
    # Highlight desen: ilk content child bare <strong>
    first_content = None
    for c in node.children:
        if isinstance(c, str):
            if str(c).strip():
                # Bos olmayan metin once gelirse strong baslik degil
                return None
            continue
        first_content = c
        break
    if first_content is not None and first_content.name == 'strong':
        return first_content
    return None


def _block_from_infobox(node, tone):
    """Bir kutu/highlight/source-card vs. node'u infoBox blok'una cevirir.

    Icindeki h2-h6 baslik veya strong.box-title varsa 'title' olarak ayrilir;
    geri kalan icerik paragraf ve liste olarak 'children' altinda toplanir."""
    title = ''
    children = []
    heading_tag = _find_infobox_title(node)
    if heading_tag:
        title = _plain_text(heading_tag)
        heading_tag.extract()

    # Icerigi paragraflar + listeler halinde topla
    for child in node.find_all(['p', 'ul', 'ol', 'li'], recursive=True):
        if child.name == 'p':
            text = _plain_text(child)
            if text:
                children.append({
                    'type': 'paragraph',
                    'text': text,
                    'html': _inline_html(child),
                })
        elif child.name in ('ul', 'ol'):
            block = _block_from_list(child)
            if block:
                children.append(block)
            # iç içe li'yi tekrar yakalamasın
            for li in child.find_all('li'):
                li.extract()
            child.extract()

    # Hiç child yoksa node'un tüm text'ini paragraf olarak ekle
    if not children:
        text = _plain_text(node)
        inner = _inline_html(node)
        if text:
            children.append({
                'type': 'paragraph',
                'text': text,
                'html': inner,
            })

    if not title and not children:
        return None
    return {
        'type': 'infoBox',
        'tone': tone,
        'title': title,
        'children': children,
    }


def _block_from_section_head(node):
    """`<div class="section-head">` desenini sectionHead blok'una cevirir.

    Yapilanma:
      <div class="section-head">
        <span class="section-num">1</span>
        <h2 class="section-title">Progresif Yuklenme</h2>
      </div>

    Donus: {type, number, title, level}. Numara (section-num) opsiyonel —
    bos string olabilir. Title yoksa None doner ve cagirici fallback'e duser
    (heading veya container recursive).
    """
    # Numara: 'section-num' class'i iceren span/div/strong veya bos.
    number = ''
    for cand in node.find_all(['span', 'div', 'strong'], recursive=True):
        cls = ' '.join(cand.get('class') or []).lower() if hasattr(cand, 'get') else ''
        if 'section-num' in cls:
            number = _plain_text(cand)
            break

    # Baslik: oncelik 'section-title' class'li h2-h6. Yoksa ilk h2-h6.
    title_tag = None
    for cand in node.find_all(['h2', 'h3', 'h4', 'h5', 'h6'], recursive=True):
        cls = ' '.join(cand.get('class') or []).lower() if hasattr(cand, 'get') else ''
        if 'section-title' in cls:
            title_tag = cand
            break
    if title_tag is None:
        title_tag = node.find(['h2', 'h3', 'h4', 'h5', 'h6'])

    if title_tag is None:
        return None
    title = _plain_text(title_tag)
    if not title:
        return None
    level = int(title_tag.name[1])
    return {
        'type': 'sectionHead',
        'number': number,
        'title': title,
        'level': max(2, min(level, 4)),
    }


def _walk_nodes(parent):
    """Üst-seviye block-level node'lari sirayla yield eder."""
    for node in parent.children:
        if isinstance(node, str):
            stripped = str(node).strip()
            if stripped:
                yield ('text', node)
            continue
        if node.name in (None, 'script', 'style', 'noscript'):
            continue
        yield (node.name, node)


# ---------------------------------------------------------------------------
# Card cluster ve layout wrapper helper'lari
# ---------------------------------------------------------------------------


def _card_kind(classes):
    """Class listesinden card turunu cikarir: 'metric' / 'feature' / None.

    EXACT class match — substring degil. Boylece 'article-card' veya
    'card-wrapper' gibi gövde sarmalayicilari yanlislikla kart sayilmaz."""
    if not classes:
        return None
    lower = {c.lower() for c in classes}
    if lower & _METRIC_CARD_CLASSES:
        return 'metric'
    if lower & _FEATURE_CARD_CLASSES:
        return 'feature'
    return None


def _is_layout_wrapper(node):
    """Bootstrap-grid layout sarmalayicisi mi? Card veya infoBox layout sayilmaz.

    ONEMLI: Yalnizca block-level container tag'lar (div/section/header/...) icin
    layout wrapper kontrolu yapilir. `<p class="mb-4">` veya `<h2 class="mt-3">`
    LAYOUT WRAPPER DEGILDIR — bunlar tek bir block (paragraph/heading) olarak
    donulmelidir. Aksi halde p'nin icine recurse edilip plain text kaybolur."""
    if not hasattr(node, 'get'):
        return False
    if node.name not in _BLOCK_CONTAINER_TAGS:
        return False
    classes = _classes(node)
    if not classes:
        return False
    if _card_kind(classes):
        return False
    if _infobox_tone(classes):
        return False
    for cls in classes:
        cls_lower = cls.lower()
        if cls_lower in _LAYOUT_CLASS_EXACT:
            return True
        for pref in _LAYOUT_CLASS_PREFIXES:
            if cls_lower.startswith(pref):
                return True
    return False


def _classify_card_wrapper(node):
    """Node'un kendisi bir card mi, yoksa tek bir card mi sarmaliyor?

    Donus: (kind, card_node) veya (None, None).
    kind: 'metric' veya 'feature'. card_node: gercek card div'i (icerik bunda)."""
    if not hasattr(node, 'get'):
        return None, None
    kind = _card_kind(_classes(node))
    if kind:
        return kind, node
    # Layout wrapper'lar tek bir card icerebilir (col-* > .card vs)
    if not _is_layout_wrapper(node):
        return None, None
    cards = []
    for d in node.find_all(['div', 'article', 'section'], recursive=True):
        k = _card_kind(_classes(d))
        if k:
            cards.append((k, d))
            if len(cards) > 1:
                # Birden fazla card sarmaliyorsa cluster degil — recurse edilecek
                return None, None
    if len(cards) == 1:
        return cards[0]
    return None, None


def _detect_card_cluster_at(children, start_idx):
    """children[start_idx]'ten itibaren ardisik card wrapper'lari toplar.

    En az 2 card varsa metricGrid/cardGrid blok dondur. Aksi halde (None, 0)."""
    cards_kind = None
    cards = []
    j = start_idx
    while j < len(children):
        ch = children[j]
        if not hasattr(ch, 'get'):
            break
        kind, card = _classify_card_wrapper(ch)
        if not kind or card is None:
            break
        if cards_kind is None:
            cards_kind = kind
        elif cards_kind != kind:
            break
        cards.append(card)
        j += 1
    consumed = j - start_idx
    if len(cards) < 2:
        return None, 0
    if cards_kind == 'metric':
        block = _build_metric_grid(cards)
    else:
        block = _build_card_grid(cards)
    return block, consumed


_METRIC_VALUE_HINT_TOKENS = ('badge', 'value', 'number', 'figure-', 'big',
                              'amount', 'count')
_METRIC_LABEL_HINT_TOKENS = ('label', 'caption', 'meta', 'desc', 'name')


def _has_class_hint(node, tokens):
    """Node'un class'larinda verilen token'lardan biri geciyor mu?"""
    classes = ' '.join((node.get('class') or [])).lower() if hasattr(node, 'get') else ''
    return any(tok in classes for tok in tokens)


def _build_metric_grid(cards):
    """Card listesinden metricGrid blok'u uret. Her item: {value, label}.

    Value bulma sirasi:
      1) Ilk h{1..6} tag'i
      2) Class isminde badge/value/number/figure- geceni iceren div/span/strong
    Label bulma sirasi:
      1) Ilk <p> tag'i
      2) Class isminde label/caption/meta/desc/name geceni iceren div/span
      3) Card'in tum metninden value cikartilarak elde edilen kalan"""
    items = []
    for card in cards:
        # Value
        value_tag = card.find(['h1', 'h2', 'h3', 'h4', 'h5', 'h6'])
        if value_tag is None:
            for n in card.find_all(['div', 'span', 'strong']):
                if _has_class_hint(n, _METRIC_VALUE_HINT_TOKENS):
                    value_tag = n
                    break
        value = _plain_text(value_tag) if value_tag else ''

        # Label
        label_tag = card.find('p')
        if label_tag is None:
            for n in card.find_all(['div', 'span']):
                if n is value_tag:
                    continue
                if _has_class_hint(n, _METRIC_LABEL_HINT_TOKENS):
                    label_tag = n
                    break
        label = _plain_text(label_tag) if label_tag else ''

        # Hala label yoksa: kart metninden value'yu cikar
        if not label and value:
            full = _plain_text(card)
            if full and full.startswith(value):
                label = full[len(value):].strip()
            elif full and value in full:
                label = full.replace(value, '', 1).strip()
            else:
                label = full

        if value or label:
            items.append({'value': value, 'label': label})
    if not items:
        return None
    return {'type': 'metricGrid', 'items': items}


def _build_card_grid(cards):
    """Card listesinden cardGrid blok'u uret. Her item: {title, body, list}.

    title: ilk h{2..6} text. body: card icindeki tum <p>'lerin {text, html}.
    list: card icindeki <li>'lerin {text, html} listesi (varsa)."""
    items = []
    for card in cards:
        title_tag = card.find(['h1', 'h2', 'h3', 'h4', 'h5', 'h6'])
        title = _plain_text(title_tag) if title_tag else ''
        body = []
        for p in card.find_all('p'):
            text = _plain_text(p)
            if text:
                body.append({'text': text, 'html': _inline_html(p)})
        list_items = []
        for ul in card.find_all(['ul', 'ol']):
            for li in ul.find_all('li', recursive=False):
                t = _plain_text(li)
                if t:
                    list_items.append({'text': t, 'html': _inline_html(li)})
        if title or body or list_items:
            items.append({
                'title': title,
                'body': body,
                'list': list_items,
            })
    if not items:
        return None
    return {'type': 'cardGrid', 'items': items}


def _process_container_children(container):
    """Container'in dogrudan cocuklarini cluster-aware sekilde isler.

    Layout wrapper'lari (row/col/container) seffaf gecer, ardisik card
    wrapper'larini cluster blok'una toplar, geri kalani _node_to_blocks'a verir."""
    children = []
    for n in container.children:
        if isinstance(n, str):
            if str(n).strip():
                children.append(n)
            continue
        if n.name in (None, 'script', 'style', 'noscript'):
            continue
        children.append(n)

    out = []
    i = 0
    while i < len(children):
        child = children[i]
        if isinstance(child, str):
            i += 1
            continue

        # 1) Cluster: ardisik (>=2) card wrapper'lari
        cluster_block, consumed = _detect_card_cluster_at(children, i)
        if cluster_block and consumed > 0:
            out.append(cluster_block)
            i += consumed
            continue

        # 2) Layout wrapper → icine in
        if _is_layout_wrapper(child):
            out.extend(_process_container_children(child))
            i += 1
            continue

        # 3) Normal node → _node_to_blocks
        out.extend(_node_to_blocks(child))
        i += 1
    return out


def _node_to_blocks(node):
    """Bir HTML node'unu bir veya birden cok blok'a cevirir."""
    if node is None:
        return []

    name = node.name
    classes = _classes(node)

    # H1 → mobilde baslik zaten ust kismda gosteriliyor, skip
    if name == 'h1':
        return []

    # Paragraf
    if name == 'p':
        is_lead = _has_class_match(classes, 'lead')
        block = _block_from_paragraph(node, is_lead=is_lead)
        return [block] if block else []

    # Başlık
    if name in ('h2', 'h3', 'h4', 'h5', 'h6'):
        block = _block_from_heading(node)
        return [block] if block else []

    # Görsel
    if name == 'figure' or (name == 'img' and node.get('src')):
        block = _block_from_figure(node)
        return [block] if block else []

    # Alıntı
    if name == 'blockquote' or _has_class_match(classes, 'quote'):
        block = _block_from_quote(node)
        if block:
            return [block]

    # Liste
    if name in ('ul', 'ol'):
        block = _block_from_list(node)
        return [block] if block else []

    # Tablo
    if name == 'table':
        block = _block_from_table(node)
        return [block] if block else []

    # Yatay çizgi
    if name == 'hr':
        return [{'type': 'divider'}]

    # Container (div/section/aside/article)
    if name in _BLOCK_CONTAINER_TAGS:
        # 1) Tek basina bir card (cluster degil) → 1-item grid
        kind = _card_kind(classes)
        if kind:
            if kind == 'metric':
                block = _build_metric_grid([node])
            else:
                block = _build_card_grid([node])
            return [block] if block else []

        # 1b) section-head desen → sectionHead block. Baslik bulunamazsa
        # None doner, asagidaki recurse fallback'i devreye girer.
        if _SECTION_HEAD_CLASS in {c.lower() for c in classes}:
            block = _block_from_section_head(node)
            if block:
                return [block]

        # 2) InfoBox adaylari (class pattern eslesmesi)
        tone = _infobox_tone(classes)
        if tone:
            block = _block_from_infobox(node, tone)
            if block:
                return [block]

        # 3) Container child'larini cluster-aware sekilde isle
        return _process_container_children(node)

    # Tanımadık tag → eger INLINE ise atla (span/strong/em/b/i/u/code...).
    # Inline icerik genelde paragraf icinde olur, root seviyesinde paragraf
    # yapmak hero badge'i veya hero-meta span'larini supheli paragraf'a cevirir.
    if name in _INLINE_TAGS:
        return []

    # Block-level bilinmeyen tag → duz metin paragraph olarak ver
    text = _plain_text(node)
    if text:
        return [{
            'type': 'paragraph',
            'text': text,
            'html': _inline_html(node),
        }]
    return []


def _normalize_article_blocks(html):
    """HTML içeriğini mobil için semantik blok listesine çevirir.

    Bos liste donerse mobil eski renderer'a (yazi_temiz) dusebilir."""
    if not html:
        return []

    soup = BeautifulSoup(html, 'html.parser')
    # Temizlik
    for tag in soup.find_all(['script', 'style', 'head', 'meta', 'link', 'noscript']):
        tag.decompose()

    # Root secimi: <body> varsa onu tercih ediyoruz cunku article'in dis
    # tarafinda <header class="hero"> gibi kardes bloklar olabilir
    # (ID 15 / Whey'de boyle: body > header.hero + div.container > article).
    # <body> yoksa (CKEditor fragmenti gibi) article/main/soup'a duser.
    root = (
        soup.find('body') or
        soup.find('main') or
        soup.find('article') or
        soup
    )

    # Cluster-aware walker: layout wrapper'lari (row/col/container) seffaf
    # gecer, ardisik card'lari (nutrition/benefit/recipe) metricGrid veya
    # cardGrid bloguna toplar, kalani _node_to_blocks'a verir.
    blocks = _process_container_children(root)

    # Bos bloklari at
    cleaned = []
    for b in blocks:
        if not b:
            continue
        if b.get('type') == 'paragraph' and not (b.get('text') or '').strip():
            continue
        cleaned.append(b)

    return cleaned


def _strip_html_text(raw_html):
    """HTML içeriğini düz metne indirger (script/style blokları dahil temizler)."""
    if not raw_html:
        return ''
    text = re.sub(
        r'<(style|script)[^>]*>.*?</\1>', '', str(raw_html),
        flags=re.DOTALL | re.IGNORECASE,
    )
    text = re.sub(r'<[^>]+>', '', text)
    text = html_lib.unescape(text)
    return ' '.join(text.split())


def _icerik_ozet(raw_html, limit=180):
    """Anasayfa/forum kartları için temiz, kısa metin özeti."""
    text = _strip_html_text(raw_html)
    if len(text) > limit:
        return text[:limit].rstrip() + '…'
    return text


def _okuma_suresi(raw_html):
    """Dakika cinsinden tahmini okuma süresi (~200 kelime/dk)."""
    kelime_sayisi = len(_strip_html_text(raw_html).split())
    if kelime_sayisi == 0:
        return 1
    return max(1, round(kelime_sayisi / 200))


# Pillow tarafindan acilan resimleri JPEG'e normalize et:
#   - animated webp/gif → ilk frame
#   - exif rotation → uygula
#   - max boyut → 1024×1024 (icerik) veya 512×512 (avatar) icin opsiyonel parametre
#   - format → daima JPEG quality 85 (Flutter image decoder garanti destekler)
# Bu sayede Flutter "EncodingError: source image cannot be decoded" hatasi almaz.

_AVATAR_MAX = (512, 512)
_CONTENT_MAX = (1280, 1280)


def _normalize_image(upload, max_size):
    """Bir UploadedFile'i acip JPEG ContentFile dondurur. Hata olursa None."""
    try:
        upload.seek(0)
    except Exception:
        pass
    try:
        img = Image.open(upload)
    except (UnidentifiedImageError, OSError, ValueError):
        return None

    # Animated formatta (gif/webp) ilk frame'i al
    if getattr(img, 'is_animated', False):
        img.seek(0)

    # EXIF rotation uygula (özellikle telefon fotoğrafları)
    try:
        from PIL import ImageOps
        img = ImageOps.exif_transpose(img)
    except Exception:
        pass

    # RGBA / P / vs. → RGB beyaz arka plan üstüne kompoze et
    if img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info):
        bg = Image.new('RGB', img.size, (255, 255, 255))
        rgba = img.convert('RGBA')
        bg.paste(rgba, mask=rgba.split()[-1])
        img = bg
    elif img.mode != 'RGB':
        img = img.convert('RGB')

    # Boyut limiti
    img.thumbnail(max_size, Image.LANCZOS)

    buf = BytesIO()
    img.save(buf, format='JPEG', quality=85, optimize=True, progressive=True)
    buf.seek(0)
    return ContentFile(buf.getvalue())


def save_uploaded_media(upload, folder):
    original_name = get_valid_filename(getattr(upload, 'name', '') or 'upload')
    stem, _ = os.path.splitext(original_name)
    stem = stem[:60] or 'upload'

    # Resim folder'lari icin normalize uygula → .jpg olarak kaydet
    if folder.rstrip('/') in ('profil_fotograflari', 'icerik_resimleri', 'ckeditor_resimleri'):
        max_size = _AVATAR_MAX if 'profil' in folder else _CONTENT_MAX
        normalized = _normalize_image(upload, max_size)
        if normalized is not None:
            filename = f'{stem}_{uuid.uuid4().hex[:12]}.jpg'
            return default_storage.save(f'{folder.rstrip("/")}/{filename}', normalized)
        # Normalize basarisiz → orijinali kaydet (fallback)

    ext = os.path.splitext(original_name)[1]
    filename = f'{stem}_{uuid.uuid4().hex[:12]}{ext.lower()}'
    try:
        upload.seek(0)
    except Exception:
        pass
    return default_storage.save(f'{folder.rstrip("/")}/{filename}', upload)


def _calc_progress(current, target):
    if target <= 0:
        return 0
    if current >= target:
        return 100
    return int((current / target) * 100)


def _metric(key, label, current, target):
    return {
        'key': key,
        'label': label,
        'current': current,
        'target': target,
        'progress': _calc_progress(current, target),
    }


def _achievement(key, name, icon, description, metrics):
    progress = min([item['progress'] for item in metrics], default=0)
    return {
        'key': key,
        'name': name,
        'icon': icon,
        'description': description,
        'progress': progress,
        'is_unlocked': progress >= 100,
        'metrics': metrics,
    }


class KategoriSerializer(serializers.ModelSerializer):
    class Meta:
        model = Kategori
        fields = '__all__'

class YazarSerializer(serializers.ModelSerializer):
    """Kullanici kimlik karti — profil, icerik yazari ve yorum yazarina gomulur.

    E-posta yalniz kullanicinin KENDISINE doner. Bu kart uc ayri yanita birden
    gomuluyor ve API'nin okuma uclari AllowAny oldugu icin `email` alani giris
    yapmamis herkese aciktı: /api/profil/<id>/ ya da /api/icerikler/ cagirarak
    tum kullanicilarin adresi toplanabiliyordu. WEB tarafinda e-posta hicbir
    sayfada gosterilmez; bu, o davranisin API karsiligi.

    Alan KALDIRILMADI, sahibi disinda bosaltildi: mobil kendi profilinde
    e-postayi user.email uzerinden okuyor (profil_model.dart:106); alan tamamen
    cikarilsaydi kullanici kendi adresini de goremezdi. Bos string donmesi
    mobilde "Henuz eklenmedi" olarak gorunur (profil_ekrani.dart _BilgiBolumu).
    """

    email = serializers.SerializerMethodField()

    def get_email(self, obj):
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if (
            getattr(user, 'is_authenticated', False)
            and getattr(user, 'id', None) == getattr(obj, 'id', None)
        ):
            return obj.email
        return ''

    class Meta:
        model = User
        fields = ['id', 'username', 'first_name', 'last_name', 'email',
                  'is_staff', 'is_superuser', 'date_joined']

class IcerikListeSerializer(serializers.ModelSerializer):
    yazar = YazarSerializer(read_only=True)
    kategori = KategoriSerializer(read_only=True)
    resim_url = serializers.SerializerMethodField()
    yorum_sayisi = serializers.IntegerField(read_only=True, default=0)
    begeni_sayisi = serializers.IntegerField(read_only=True, default=0)
    begendim = serializers.SerializerMethodField()
    kaydedildi = serializers.SerializerMethodField()
    ozet = serializers.SerializerMethodField()
    okuma_suresi = serializers.SerializerMethodField()
    web_url = serializers.SerializerMethodField()

    def get_web_url(self, obj):
        return icerik_web_url(obj)

    def get_resim_url(self, obj):
        return _absolute_media_url(obj.resim)

    def get_begendim(self, obj):
        liked_ids = self.context.get('liked_icerik_ids') or set()
        return obj.id in liked_ids

    def get_kaydedildi(self, obj):
        saved_ids = self.context.get('saved_icerik_ids') or set()
        return obj.id in saved_ids

    def get_ozet(self, obj):
        return _icerik_ozet(obj.yazi)

    def get_okuma_suresi(self, obj):
        return _okuma_suresi(obj.yazi)

    class Meta:
        model = Icerik
        fields = ['id', 'baslik', 'slug', 'web_url', 'resim', 'resim_url',
                  'tur', 'tarih', 'yazar', 'kategori', 'yorum_sayisi',
                  'begeni_sayisi', 'begendim', 'kaydedildi', 'ozet',
                  'okuma_suresi']

class IcerikDetaySerializer(serializers.ModelSerializer):
    yazar = YazarSerializer(read_only=True)
    kategori = KategoriSerializer(read_only=True)
    yazi_temiz = serializers.SerializerMethodField()
    yazi_mobil_bloklar = serializers.SerializerMethodField()
    resim_url = serializers.SerializerMethodField()
    yorum_sayisi = serializers.IntegerField(read_only=True, default=0)
    begeni_sayisi = serializers.IntegerField(read_only=True, default=0)
    begendim = serializers.SerializerMethodField()
    kaydedildi = serializers.SerializerMethodField()
    ozet = serializers.SerializerMethodField()
    okuma_suresi = serializers.SerializerMethodField()
    web_url = serializers.SerializerMethodField()

    def get_web_url(self, obj):
        return icerik_web_url(obj)

    def get_ozet(self, obj):
        return _icerik_ozet(obj.yazi)

    def get_okuma_suresi(self, obj):
        return _okuma_suresi(obj.yazi)

    def get_yazi_temiz(self, obj):
        return _clean_article_html(obj.yazi)

    def get_yazi_mobil_bloklar(self, obj):
        # Mobil uygulamanin native render edebilecegi semantik blok listesi.
        # Bos liste donerse mobil eski yazi_temiz path'ine duser.
        try:
            return _normalize_article_blocks(obj.yazi)
        except Exception:
            # Bir blok hatasi tum makaleyi cokertmesin → bos dondur, mobil eski
            # renderer'i kullansin. AMA sessiz kalma: production loglarinda
            # hangi makalede hata oldugu (icerik_id) ve traceback gorunur olsun.
            logger.exception(
                'Article mobile block normalization failed',
                extra={'icerik_id': getattr(obj, 'id', None)},
            )
            return []

    def get_resim_url(self, obj):
        return _absolute_media_url(obj.resim)

    def get_begendim(self, obj):
        liked_ids = self.context.get('liked_icerik_ids') or set()
        return obj.id in liked_ids

    def get_kaydedildi(self, obj):
        saved_ids = self.context.get('saved_icerik_ids') or set()
        return obj.id in saved_ids

    class Meta:
        model = Icerik
        fields = '__all__'

class IcerikOlusturSerializer(serializers.ModelSerializer):
    resim = serializers.FileField(required=False, allow_null=True, write_only=True)

    class Meta:
        model = Icerik
        fields = ['baslik', 'yazi', 'kategori', 'resim']

    def validate_yazi(self, value):
        """Kullanıcı HTML'ini kaydedilmeden ÖNCE temizle (stored XSS koruması).

        Mobil API'den gelen içerik de WEB'de ham HTML olarak render ediliyor
        (`{{ icerik.yazi|local_image_attrs }}` → mark_safe). Mobil okuma
        tarafında normalizer ile temizleniyordu ama YAZMA tarafında hiç
        temizlenmiyordu — yani zararlı HTML veritabanına yazılabiliyordu.
        WEB ile birebir aynı kurallar uygulanır (parite).
        """
        return sanitize_article_html(value or '')

    def create(self, validated_data):
        """WEB ile aynı yetki kuralları.

        WEB'in `icerik_ekle` view'ı normal kullanıcıya 'tur' seçimi
        vermiyor ve her halükarda 'soru' olarak kaydediyor ("Bypass
        koruması", posts/views.py). API'de `tur` alanı forma gırilmediği
        için model varsayılanı ('haber') uygulanıyor ve içerik ana sayfada
        haber olarak çıkıyordu. Artık superuser olmayan kullanıcı da
        'soru' üretir.
        """
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if user is not None and not getattr(user, 'is_superuser', False):
            validated_data['tur'] = 'soru'
        return super().create(validated_data)

class YorumSerializer(serializers.ModelSerializer):
    yazar = YazarSerializer(read_only=True)
    icerik = serializers.PrimaryKeyRelatedField(read_only=True)
    parent = serializers.PrimaryKeyRelatedField(
        queryset=Yorum.objects.all(),
        required=False,
        allow_null=True,
    )
    begeni_sayisi = serializers.IntegerField(read_only=True, default=0)
    begendim = serializers.SerializerMethodField()
    yanit_sayisi = serializers.SerializerMethodField()
    toplam_yanit_sayisi = serializers.SerializerMethodField()
    has_more_replies = serializers.SerializerMethodField()

    class Meta:
        model = Yorum
        fields = ['id', 'mesaj', 'tarih', 'icerik', 'yazar', 'parent', 'depth',
                  'begeni_sayisi', 'begendim', 'yanit_sayisi',
                  'toplam_yanit_sayisi', 'has_more_replies']
        read_only_fields = ['id', 'tarih', 'icerik', 'yazar', 'depth',
                            'begeni_sayisi', 'begendim', 'yanit_sayisi',
                            'toplam_yanit_sayisi', 'has_more_replies']

    def get_begendim(self, obj):
        liked_ids = self.context.get('liked_yorum_ids') or set()
        return obj.id in liked_ids

    def get_yanit_sayisi(self, obj):
        counts = self.context.get('yanit_sayisi_by_id') or {}
        return counts.get(obj.id, 0)

    def get_toplam_yanit_sayisi(self, obj):
        counts = self.context.get('toplam_yanit_sayisi_by_id') or {}
        return counts.get(obj.id, 0)

    def get_has_more_replies(self, obj):
        ids = self.context.get('has_more_reply_ids') or set()
        return obj.id in ids

    def validate_parent(self, parent):
        icerik_id = self.context.get('icerik_id')
        if parent is not None and icerik_id and parent.icerik_id != int(icerik_id):
            raise serializers.ValidationError('Yanıt verilen yorum bu içeriğe ait değil.')
        return parent


class YorumOzetSerializer(serializers.ModelSerializer):
    """Profil 'Beğenilenler' sekmesi için yorum + ait olduğu içerik özeti."""

    yazar = YazarSerializer(read_only=True)
    icerik_baslik = serializers.CharField(source='icerik.baslik', read_only=True)

    class Meta:
        model = Yorum
        fields = ['id', 'mesaj', 'tarih', 'icerik', 'icerik_baslik', 'yazar']

class ProfilSerializer(serializers.ModelSerializer):
    user = YazarSerializer(read_only=True)
    foto = serializers.FileField(required=False, allow_null=True)
    foto_url = serializers.SerializerMethodField()
    post_count = serializers.SerializerMethodField()
    date_joined = serializers.SerializerMethodField()
    is_staff = serializers.SerializerMethodField()
    is_superuser = serializers.SerializerMethodField()
    rozetler = serializers.SerializerMethodField()
    gunluk_aktivite = serializers.SerializerMethodField()
    son_aktiviteler = serializers.SerializerMethodField()

    class Meta:
        model = Profil
        fields = [
            'id', 'user', 'hakkinda', 'foto', 'foto_url', 'is_banned',
            'cinsiyet', 'boy', 'kilo', 'hedef_kilo', 'baslangic_kilo',
            'fitness_hedefi', 'dogum_tarihi', 'is_onboarded',
            'gunluk_su_hedefi_ml',
            'post_count', 'date_joined', 'is_staff', 'is_superuser',
            'rozetler', 'gunluk_aktivite', 'son_aktiviteler',
        ]
        read_only_fields = [
            'id', 'user', 'foto_url', 'is_banned', 'cinsiyet', 'baslangic_kilo',
            'dogum_tarihi', 'post_count',
            'date_joined', 'is_staff', 'is_superuser', 'is_onboarded', 'rozetler',
            'gunluk_aktivite', 'son_aktiviteler',
        ]

    # Biyometrik/kisisel alanlar yalniz profil sahibine gorunur.
    #
    # ProfilDetay permission_classes=[AllowAny] oldugu icin GET
    # /api/profil/<user_id>/ herkese aciktir; maskeleme olmadan bir kullanici
    # id denemesiyle baskasinin boyunu, kilosunu, hedefini ve dogum tarihini
    # okuyabiliyordu. WEB tarafinda ayni veri zaten korunuyor: profil.html
    # BIYOMETRI blogunu {% if request.user == profil_sahibi %} ile sariyor.
    # Bu, o davranisin API karsiligi — parite acigini kapatir.
    #
    # Yalniz OKUMA yolunu etkiler (to_representation); validate/update
    # mantigina dokunmaz. gunluk_aktivite ve son_aktiviteler zaten kendi
    # icinde _is_profile_owner ile korunuyordu.
    SAHIBE_OZEL_ALANLAR = (
        'boy',
        'kilo',
        'hedef_kilo',
        'baslangic_kilo',
        'dogum_tarihi',
        'cinsiyet',
        'fitness_hedefi',
        'gunluk_su_hedefi_ml',
    )

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not self._is_profile_owner(instance):
            for alan in self.SAHIBE_OZEL_ALANLAR:
                if alan in data:
                    data[alan] = None
        return data

    def validate(self, attrs):
        instance = self.instance
        if getattr(instance, 'is_onboarded', False):
            for field_name in ONBOARDING_REQUIRED_FIELDS:
                value = attrs.get(field_name, getattr(instance, field_name, None))
                if value in (None, ''):
                    raise serializers.ValidationError(
                        {field_name: 'Onboarding tamamlanan profilde bu alan boş bırakılamaz.'}
                    )
        for field_name in ('boy', 'kilo', 'hedef_kilo'):
            value = attrs.get(field_name)
            if value is not None and value <= 0:
                raise serializers.ValidationError({field_name: 'Deger 0dan buyuk olmalidir.'})
        return attrs

    def get_foto_url(self, obj):
        return _absolute_media_url(obj.foto)

    def update(self, instance, validated_data):
        foto = validated_data.pop('foto', serializers.empty)

        # baslangic_kilo logic: hedef_kilo degisirse veya ilk kez set ediliyorsa
        # baslangic_kilo'yu yeni kilo'ya esitle (RESET). Sadece kilo guncellendi
        # ise dokunma.
        eski_hedef = instance.hedef_kilo
        yeni_hedef = validated_data.get('hedef_kilo', eski_hedef)
        yeni_kilo = validated_data.get('kilo', instance.kilo)
        if yeni_hedef is not None and yeni_hedef != eski_hedef and yeni_kilo is not None:
            validated_data['baslangic_kilo'] = yeni_kilo
        elif instance.baslangic_kilo is None and yeni_kilo is not None and yeni_hedef is not None:
            # Eski kayitlarda geri uyumluluk: baslangic_kilo NULL ise doldur.
            validated_data['baslangic_kilo'] = yeni_kilo

        instance = super().update(instance, validated_data)

        if foto is not serializers.empty:
            if foto in (None, ''):
                instance.foto = None
            else:
                instance.foto = save_uploaded_media(foto, 'profil_fotograflari')
            instance.save(update_fields=['foto'])

        return instance

    def get_post_count(self, obj):
        return Icerik.objects.filter(yazar=obj.user).count()

    def get_date_joined(self, obj):
        return obj.user.date_joined.isoformat()

    def get_is_staff(self, obj):
        return obj.user.is_staff

    def get_is_superuser(self, obj):
        return obj.user.is_superuser

    def get_rozetler(self, obj):
        # Yalniz yayinda olan icerik/yorumlar sayilir (WEB rozet mantigiyla parite).
        toplam_soru = Icerik.objects.filter(
            yazar=obj.user, tur='soru', durum=YAYIN_DURUMU_YAYINDA,
        ).count()
        toplam_yorum = Yorum.objects.filter(
            yazar=obj.user, durum=YAYIN_DURUMU_YAYINDA,
        ).count()
        yapilan_begeni = (
            YorumBegenenler.objects.filter(
                user=obj.user,
                yorum__durum=YAYIN_DURUMU_YAYINDA,
                yorum__icerik__durum=YAYIN_DURUMU_YAYINDA,
            ).count()
            + IcerikBegenenler.objects.filter(
                user=obj.user, icerik__durum=YAYIN_DURUMU_YAYINDA,
            ).count()
        )

        # Esikler tek kaynaktan: posts_rozet tablosu (yoksa varsayilanlar).
        h = rozet_hedefleri()
        aktif_soru = _metric('soru', 'Soru Sor', toplam_soru, h['aktif']['soru'])
        aktif_yorum = _metric('yorum', 'Yorum Yap', toplam_yorum, h['aktif']['yorum'])
        aktif_begeni = _metric('begeni', 'Begeni At', yapilan_begeni, h['aktif']['begeni'])
        vip_soru = _metric('soru', 'Soru Sor', toplam_soru, h['vip']['soru'])
        vip_yorum = _metric('yorum', 'Yorum Yap', toplam_yorum, h['vip']['yorum'])
        vip_begeni = _metric('begeni', 'Begeni At', yapilan_begeni, h['vip']['begeni'])

        items = [
            _achievement(
                'ilk_adim',
                'Ilk Adim',
                'target',
                'Ilk sorunu sorarak topluluga katil.',
                [_metric('soru', 'Soru Sor', toplam_soru, h['ilk_adim']['soru'])],
            ),
            _achievement(
                'aktif',
                'Aktif',
                'star',
                'Soru, yorum ve begeni hedeflerini tamamla.',
                [aktif_soru, aktif_yorum, aktif_begeni],
            ),
            _achievement(
                'begenme',
                'Begeni Tutkunu',
                'heart',
                'Topluluktaki yorum ve icerikleri begenerek destek ol.',
                [_metric('begeni', 'Begeni At', yapilan_begeni, h['begenme']['begeni'])],
            ),
            _achievement(
                'konuskan',
                'Konuskan',
                'chat',
                'Yorum yaparak tartismalara katil.',
                [_metric('yorum', 'Yorum Yap', toplam_yorum, h['konuskan']['yorum'])],
            ),
            _achievement(
                'populer',
                'Populer',
                'flame',
                'Sorularinla topluluga yon ver.',
                [_metric('soru', 'Soru Sor', toplam_soru, h['populer']['soru'])],
            ),
            _achievement(
                'vip',
                'VIP',
                'crown',
                'Tum ileri seviye topluluk hedeflerini tamamla.',
                [vip_soru, vip_yorum, vip_begeni],
            ),
        ]

        # --- Django admin panelinden eklenen rozetler ---
        # posts_rozet tablosundaki aktif kayitlar buraya otomatik eklenir.
        # Yerlesik 6 rozet yukarida zaten olusturuldu; seed kayitlari ikinci
        # kez listelenmesin diye key bazinda haric tutulur.
        try:
            for rozet in Rozet.objects.filter(aktif=True).exclude(key__in=BUILTIN_ROZET_KEYS):
                rozet_metrics = []
                if rozet.hedef_soru > 0:
                    rozet_metrics.append(_metric('soru', 'Soru Sor', toplam_soru, rozet.hedef_soru))
                if rozet.hedef_yorum > 0:
                    rozet_metrics.append(_metric('yorum', 'Yorum Yap', toplam_yorum, rozet.hedef_yorum))
                if rozet.hedef_begeni > 0:
                    rozet_metrics.append(_metric('begeni', 'Begeni At', yapilan_begeni, rozet.hedef_begeni))
                if not rozet_metrics:
                    continue
                items.append(_achievement(
                    rozet.key,
                    rozet.isim,
                    rozet.ikon,
                    rozet.aciklama,
                    rozet_metrics,
                ))
        except Exception:
            # Tablo henuz olusmadiysa (migration oncesi) sessizce gec.
            pass

        return {
            'counts': {
                'soru': toplam_soru,
                'yorum': toplam_yorum,
                'begeni': yapilan_begeni,
            },
            'items': items,
            'ilk_adim': items[0]['progress'],
            'aktif': items[1]['progress'],
            'aktif_detay': {
                'soru': aktif_soru['progress'],
                'yorum': aktif_yorum['progress'],
                'begeni': aktif_begeni['progress'],
            },
            'begenme': items[2]['progress'],
            'konuskan': items[3]['progress'],
            'populer': items[4]['progress'],
            'vip_soru': vip_soru['progress'],
            'vip_yorum': vip_yorum['progress'],
            'vip_begeni': vip_begeni['progress'],
        }

    def get_gunluk_aktivite(self, obj):
        if not self._is_profile_owner(obj):
            return {'average_minutes': 0, 'days': []}

        today = timezone.localtime(timezone.now()).date()
        join_date = timezone.localtime(obj.user.date_joined).date()
        thirty_days_ago = today - timedelta(days=29)
        start_date = max(join_date, thirty_days_ago)
        days_to_show = (today - start_date).days + 1
        dates = [today - timedelta(days=i) for i in range(days_to_show - 1, -1, -1)]

        activity_rows = GunlukAktivite.objects.filter(
            user=obj.user,
            tarih__gte=dates[0],
        ).values('tarih', 'sure_dk')
        activity_by_date = {row['tarih']: row['sure_dk'] for row in activity_rows}
        days = [
            {
                'iso_date': date.isoformat(),
                'date': f'{date.day} {AYLAR_TR[date.month]}',
                'day': date.day,
                'month': AYLAR_TR[date.month],
                'minutes': activity_by_date.get(date, 0),
            }
            for date in dates
        ]
        total_minutes = sum(day['minutes'] for day in days)
        average_minutes = int(total_minutes / len(days)) if days else 0

        return {'average_minutes': average_minutes, 'days': days}

    def get_son_aktiviteler(self, obj):
        if not self._is_profile_owner(obj):
            return []

        activities = Aktivite.objects.filter(user=obj.user).select_related(
            'icerik',
            'yorum',
        ).order_by('-tarih')[:5]

        return [
            {
                'id': activity.id,
                'type': activity.tur,
                'detail': activity.detay,
                'date': activity.tarih.isoformat(),
                'content_id': activity.icerik_id,
                'content_title': activity.icerik.baslik if activity.icerik else None,
                'comment_id': activity.yorum_id,
            }
            for activity in activities
        ]

    def _is_profile_owner(self, obj):
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        return bool(
            getattr(user, 'is_authenticated', False)
            and getattr(user, 'id', None) == obj.user_id
        )


class OnboardingSerializer(serializers.ModelSerializer):
    # Ad/Soyad onboarding'de zorunlu — bos gecilemez (mobil/web ile tutarli).
    first_name = serializers.CharField(required=True, allow_blank=False, max_length=150, trim_whitespace=True)
    last_name = serializers.CharField(required=True, allow_blank=False, max_length=150, trim_whitespace=True)
    # Onboarding kesin secim ister: cinsiyet E veya K, 'B' kabul edilmez.
    cinsiyet = serializers.ChoiceField(choices=ONBOARDING_CINSIYET_CHOICES, required=True)
    boy = serializers.DecimalField(max_digits=5, decimal_places=1, min_value=Decimal('0.1'), required=True)
    kilo = serializers.DecimalField(max_digits=5, decimal_places=1, min_value=Decimal('0.1'), required=True)
    hedef_kilo = serializers.DecimalField(max_digits=5, decimal_places=1, min_value=Decimal('0.1'), required=True)
    # Sabit secimli liste — serbest metin reddedilir, NutritionCalculator
    # bu stringlerin contains() kontrolleriyle TDEE'yi ayarlar.
    fitness_hedefi = serializers.ChoiceField(
        choices=[(g, g) for g in ONBOARDING_GOAL_CHOICES],
        required=True,
    )
    dogum_tarihi = serializers.DateField(required=True)

    class Meta:
        model = Profil
        fields = [
            'first_name',
            'last_name',
            'cinsiyet',
            'dogum_tarihi',
            'boy',
            'kilo',
            'hedef_kilo',
            'fitness_hedefi',
        ]

    def update(self, instance, validated_data):
        first_name = validated_data.pop('first_name', None)
        last_name = validated_data.pop('last_name', None)

        user_update_fields = []
        if first_name is not None:
            instance.user.first_name = first_name
            user_update_fields.append('first_name')
        if last_name is not None:
            instance.user.last_name = last_name
            user_update_fields.append('last_name')
        if user_update_fields:
            instance.user.save(update_fields=user_update_fields)

        for field_name, value in validated_data.items():
            setattr(instance, field_name, value)
        # Onboarding ilk kez tamamlaniyor → baslangic_kilo = onboarding'de girilen kilo
        if instance.kilo is not None and instance.hedef_kilo is not None:
            instance.baslangic_kilo = instance.kilo
        instance.is_onboarded = True
        instance.save()
        return instance

class BesinPorsiyonSerializer(serializers.ModelSerializer):
    class Meta:
        model = BesinPorsiyon
        fields = ['id', 'isim', 'gram_esdegeri', 'varsayilan', 'sira']


class BesinAliasSerializer(serializers.ModelSerializer):
    class Meta:
        model = BesinAlias
        fields = ['isim']


class BesinSerializer(serializers.ModelSerializer):
    porsiyonlar = BesinPorsiyonSerializer(many=True, read_only=True)
    aliases = serializers.SerializerMethodField()

    def get_aliases(self, obj):
        aliases = getattr(obj, 'aliases', None)
        if aliases is None:
            return []
        if hasattr(aliases, 'all'):
            aliases = aliases.all()
        return [alias.isim for alias in aliases]

    class Meta:
        model = Besin
        fields = '__all__'


class BesinSyncSerializer(serializers.ModelSerializer):
    """Mobil yerel besin senkronu icin sabit, acik alanli kontrat.

    `id` sunucu PK'sidir (mobil ogun eklerken besin_id olarak gonderir ve kayit
    'dogrulanmis' olur). `kaynak_id` mobilin bundled seed besinini bu satira
    eslestirmesini saglar. `updated_at` ile mobil yalniz degisenleri uygular.
    """
    porsiyonlar = BesinPorsiyonSerializer(many=True, read_only=True)
    aliases = serializers.SerializerMethodField()

    def get_aliases(self, obj):
        aliases = getattr(obj, 'aliases', None)
        if aliases is None:
            return []
        if hasattr(aliases, 'all'):
            aliases = aliases.all()
        return [alias.isim for alias in aliases]

    class Meta:
        model = Besin
        fields = [
            'id',
            'kaynak_id',
            'isim',
            'isim_ingilizce',
            'marka',
            'barkod',
            'kalori_100g',
            'protein_100g',
            'karbonhidrat_100g',
            'yag_100g',
            'sodyum_100g',
            'potasyum_100g',
            'kolesterol_100g',
            'lif_100g',
            'seker_100g',
            'doymus_yag_100g',
            'is_verified',
            'quality_score',
            'quality_status',
            'source_type',
            'updated_at',
            'aliases',
            'porsiyonlar',
        ]


class OgunKaydiSerializer(serializers.ModelSerializer):
    besin_id = serializers.IntegerField(read_only=True)
    porsiyon = BesinPorsiyonSerializer(read_only=True)
    porsiyon_id = serializers.IntegerField(write_only=True, required=False, allow_null=True)

    class Meta:
        model = OgunKaydi
        fields = [
            'id',
            'tarih',
            'ogun_tipi',
            'besin_id',
            'porsiyon',
            'porsiyon_id',
            'besin_isim',
            'miktar',
            'miktar_birimi',
            'kalori',
            'protein',
            'karbonhidrat',
            'yag',
        ]
        read_only_fields = ['id', 'besin_id', 'porsiyon', 'kalori', 'protein', 'karbonhidrat', 'yag']


class GunlukBeslenmeSuSerializer(serializers.ModelSerializer):
    toplam_kalori = serializers.IntegerField(source='kalori_kcal', read_only=True)
    toplam_protein = serializers.DecimalField(source='protein_g', max_digits=5, decimal_places=1, read_only=True)
    toplam_karbonhidrat = serializers.DecimalField(source='karbonhidrat_g', max_digits=5, decimal_places=1, read_only=True)
    toplam_yag = serializers.DecimalField(source='yag_g', max_digits=5, decimal_places=1, read_only=True)
    ogunler = serializers.SerializerMethodField()

    def get_ogunler(self, obj):
        return self.context.get(
            'ogunler',
            {'sabah': [], 'ogle': [], 'aksam': [], 'atistirmalik': []},
        )

    class Meta:
        model = GunlukBeslenmeSu
        fields = [
            'tarih',
            'su_ml',
            'kalori_kcal',
            'protein_g',
            'karbonhidrat_g',
            'yag_g',
            'toplam_kalori',
            'toplam_protein',
            'toplam_karbonhidrat',
            'toplam_yag',
            'ogunler',
        ]
        read_only_fields = ['tarih']
