"""AI asistan eylem kartları ve Besin DB doğrulaması (grounding).

Akış:
  1. Öğün planlama niyetinde sistem prompt'una ``ACTION_INSTRUCTION`` eklenir;
     model somut bir öğün önerdiğinde yanıtın sonuna makine-okunur bir
     ``fitrehber-oneri`` bloğu yazar.
  2. ``extract_action_block`` bu bloğu yanıttan ayıklar (kullanıcı görmez).
  3. ``ground_action`` her besini ``Besin`` tablosunda arar; bulursa kalori ve
     makroları LLM tahmini yerine veritabanındaki 100 g değerlerinden hesaplar.
     Böylece "Öğünüme Ekle" kartındaki sayılar beslenme ekranıyla birebir tutar.

Ayrıca ``build_staple_foods_context`` öğün planlamasında modele doğrulanmış
temel besinlerin gerçek 100 g değerlerini verir (retrieval-augmented).
"""

import json
import logging
import re
import unicodedata
from decimal import Decimal

from django.db.models import Q

from .models import Besin, BesinAlias, BesinPorsiyon

logger = logging.getLogger(__name__)

VALID_MEAL_TYPES = ('sabah', 'ogle', 'aksam', 'atistirmalik')
MAX_ACTION_ITEMS = 8
MAX_ITEM_GRAMS = 1500

ACTION_BLOCK_RE = re.compile(
    r'```\s*fitrehber-oneri\s*(\{.*?\})\s*```',
    re.DOTALL | re.IGNORECASE,
)

ACTION_INSTRUCTION = """
EYLEM KARTI KURALI: Yanıtında kullanıcıya somut, hemen uygulanabilir TEK bir öğün (besin + gram) önerdiysen, yanıtın EN SONUNA aşağıdaki formatta makine-okunur bir blok ekle. Kullanıcı bu bloğu görmeyecek; uygulama onu "Öğünüme Ekle" kartına çevirecek.
```fitrehber-oneri
{"ogun_tipi": "aksam", "baslik": "Yüksek proteinli akşam tabağı", "besinler": [{"isim": "Tavuk göğsü", "gram": 150}, {"isim": "Bulgur pilavı", "gram": 120}]}
```
- ogun_tipi yalnızca: sabah, ogle, aksam, atistirmalik.
- Besin isimlerini sade ve Türkçe yaz (marka yazma), miktarı gram cinsinden ver.
- En fazla 6 besin. Genel bilgi verdiysen veya birden fazla alternatif sıraladıysan bloğu EKLEME.
""".strip()

# Öğün planlamasında modele gerçek değerleri verilecek temel besinler.
STAPLE_FOOD_NAMES = (
    'Tavuk göğsü', 'Yumurta', 'Süzme yoğurt', 'Yoğurt', 'Lor peyniri',
    'Beyaz peynir', 'Ton balığı', 'Somon', 'Kırmızı mercimek', 'Nohut',
    'Bulgur', 'Yulaf', 'Pirinç', 'Tam buğday ekmeği', 'Muz', 'Elma',
    'Ceviz', 'Badem', 'Zeytinyağı', 'Süt', 'Kefir', 'Patates',
)


FALLBACK_HOUSEHOLD_GRAMS = {
    'kase': 250.0,
    'orta kase': 250.0,
    'kucuk kase': 180.0,
    'kepce': 90.0,
    'yemek kasigi': 15.0,
    'corba kasigi': 15.0,
    'tatli kasigi': 5.0,
    'cay kasigi': 2.5,
    'su bardagi': 200.0,
    'cay bardagi': 100.0,
    'dilim': 30.0,
    'porsiyon': 150.0,
    'tabak': 200.0,
    'adet': 100.0,
}


def _norm(value):
    """WEB `posts.besin_quality.normalize_food_text` ile birebir aynı çıktıyı üretir.

    `'İ'.casefold()` Python'da `'i' + U+0307` ürettiği için NFKD ayrıştırması
    ve birleştirici karakter (`combining`) temizliği zorunludur; aksi halde
    `'İ'` içeren besinler `BesinAlias.normalized` üzerinde eşleşmez.
    """
    text = str(value or '').strip().casefold()
    text = (
        text
        .replace('ı', 'i')
        .replace('ğ', 'g')
        .replace('ü', 'u')
        .replace('ş', 's')
        .replace('ö', 'o')
        .replace('ç', 'c')
    )
    normalized = unicodedata.normalize('NFKD', text)
    stripped = ''.join(ch for ch in normalized if not unicodedata.combining(ch))
    return ' '.join(stripped.split())


def _fmt(value):
    text = f'{float(value):.1f}'
    return text.rstrip('0').rstrip('.')


def extract_action_block(answer):
    """Yanıttaki ``fitrehber-oneri`` bloğunu ayıklar.

    ``(temiz_yanit, ham_dict | None)`` döner. JSON bozuksa blok yine de
    kullanıcıdan gizlenir ama eylem üretilmez.
    """
    if not answer:
        return answer, None
    match = ACTION_BLOCK_RE.search(answer)
    if not match:
        return answer, None

    cleaned = (answer[:match.start()] + answer[match.end():]).strip()
    try:
        data = json.loads(match.group(1))
    except (json.JSONDecodeError, ValueError):
        logger.info('AI eylem blogu JSON olarak cozulemedi.')
        return cleaned, None
    if not isinstance(data, dict):
        return cleaned, None
    return cleaned, data


def _find_besin(name):
    """İsme göre en uygun Besin kaydını bulur (doğrulanmış kayıt öncelikli)."""
    clean = (name or '').strip()
    if not clean:
        return None

    exact = (
        Besin.objects.filter(isim__iexact=clean)
        .order_by('-is_verified', '-quality_score', 'id')
        .first()
    )
    if exact:
        return exact

    alias = (
        BesinAlias.objects.filter(normalized=_norm(clean))
        .select_related('besin')
        .order_by('-besin__is_verified', '-besin__quality_score', 'id')
        .first()
    )
    if alias and alias.besin_id:
        return alias.besin

    starts = (
        Besin.objects.filter(
            Q(isim__istartswith=clean) | Q(isim_ingilizce__iexact=clean)
        )
        .order_by('-is_verified', '-quality_score', 'id')
        .first()
    )
    if starts:
        return starts

    # Son çare: tüm kelimeleri içeren (ör. "tavuk göğüs ızgara").
    words = [w for w in clean.split() if len(w) >= 3][:3]
    if not words:
        return None
    qs = Besin.objects.all()
    for word in words:
        qs = qs.filter(isim__icontains=word)
    return qs.order_by('-is_verified', '-quality_score', 'id').first()


def _resolve_item_grams(raw_item, besin=None):
    """Öğün kalemindeki gram veya ev ölçüsü (miktar + birim) değerini grama çevirir.

    Öncelik:
      1. Doğrudan `gram` alanı verilmişse (>0) onu kullanır.
      2. `miktar` + `birim` verilmişse ve birim 'g'/'gram'/'ml' dışında bir ev
         ölçüsüyse önce eşleşen `Besin` kaydının `BesinPorsiyon` tablosuna,
         bulunamazsa standart `FALLBACK_HOUSEHOLD_GRAMS` sözlüğüne bakar.
    """
    try:
        explicit_gram = float(raw_item.get('gram') or 0)
    except (TypeError, ValueError):
        explicit_gram = 0.0
    if explicit_gram > 0:
        return explicit_gram

    try:
        miktar = float(raw_item.get('miktar') or raw_item.get('adet') or 0)
    except (TypeError, ValueError):
        miktar = 0.0
    if miktar <= 0:
        return 0.0

    birim_raw = str(raw_item.get('birim') or raw_item.get('porsiyon') or '').strip()
    birim_norm = _norm(birim_raw)
    if not birim_norm or birim_norm in ('g', 'gr', 'gram', 'ml', 'mililitre'):
        return miktar

    if besin is not None:
        portions = getattr(besin, 'porsiyon_listesi', None)
        if portions is None and getattr(besin, 'id', None) is not None:
            try:
                portions = list(
                    BesinPorsiyon.objects
                    .filter(besin_id=besin.id)
                    .order_by('sira', 'id')
                )
            except Exception:
                portions = []
        if portions:
            matched_portion = None
            for p in portions:
                p_norm = _norm(getattr(p, 'isim', ''))
                if p_norm and (
                    p_norm == birim_norm
                    or birim_norm in p_norm
                    or p_norm in birim_norm
                ):
                    matched_portion = p
                    break
            if matched_portion is None and birim_norm in ('porsiyon', 'adet', 'servis', 'tabak'):
                matched_portion = next(
                    (p for p in portions if getattr(p, 'varsayilan', False)),
                    portions[0],
                )
            if matched_portion is not None:
                try:
                    gram_esdegeri = float(getattr(matched_portion, 'gram_esdegeri', 0) or 0)
                except (TypeError, ValueError):
                    gram_esdegeri = 0.0
                if gram_esdegeri > 0:
                    return miktar * gram_esdegeri

    unit_grams = FALLBACK_HOUSEHOLD_GRAMS.get(birim_norm, 1.0)
    return miktar * unit_grams


def ground_action(raw, find_besin=None, keep_unmatched=False):
    """LLM'in ham öğün önerisini doğrulanmış bir eylem kartına çevirir.

    ``find_besin`` testlerde DB yerine sahte arama enjekte etmek içindir.
    ``keep_unmatched=False`` (varsayılan, canlı mobil uygulama) iken
    veritabanında eşleşmeyen besinler uydurma makro riskine karşı karttan
    düşürülür. ``keep_unmatched=True`` (eşleştirilmiş deneysel değerlendirme)
    iken eşleşmeyen bileşenin öğün toplamında 0 kcal sayılarak negatif sapma
    üretmemesi için modelin ham bileşen tahmini ``dogrulanmis=False`` olarak
    korunur. Geçerli besin kalmazsa ``None`` döner.
    """
    if not isinstance(raw, dict):
        return None
    find_besin = find_besin or _find_besin

    ogun_tipi = str(raw.get('ogun_tipi') or '').strip().lower()
    if ogun_tipi not in VALID_MEAL_TYPES:
        ogun_tipi = 'atistirmalik'

    raw_items = raw.get('besinler')
    if not isinstance(raw_items, list):
        return None

    items = []
    for raw_item in raw_items[:MAX_ACTION_ITEMS]:
        if not isinstance(raw_item, dict):
            continue
        isim = str(raw_item.get('isim') or '').strip()[:150]
        if not isim:
            continue

        pre_gram = _resolve_item_grams(raw_item, besin=None)
        if pre_gram <= 0 or pre_gram > MAX_ITEM_GRAMS:
            continue

        try:
            besin = find_besin(isim)
        except Exception:
            logger.warning('AI eylem besin aramasi basarisiz.', exc_info=True)
            besin = None

        if besin is None:
            if not keep_unmatched:
                # Doğrulanamayan besini karta koymuyoruz: uydurma makro riski.
                continue
            try:
                raw_kcal = int(round(float(raw_item.get('kalori') or 0)))
                raw_p = round(float(raw_item.get('protein') or 0), 1)
                raw_k = round(float(raw_item.get('karbonhidrat') or 0), 1)
                raw_y = round(float(raw_item.get('yag') or 0), 1)
            except (TypeError, ValueError):
                continue
            items.append({
                'besin_id': None,
                'isim': isim,
                'gram': round(pre_gram, 1),
                'kalori': max(0, raw_kcal),
                'protein': max(0.0, raw_p),
                'karbonhidrat': max(0.0, raw_k),
                'yag': max(0.0, raw_y),
                'dogrulanmis': False,
            })
            continue

        gram = _resolve_item_grams(raw_item, besin=besin)
        if gram <= 0 or gram > MAX_ITEM_GRAMS:
            continue

        factor = Decimal(str(gram)) / Decimal('100')
        items.append({
            'besin_id': besin.id,
            'isim': besin.isim,
            'gram': round(gram, 1),
            'kalori': int(round(float(besin.kalori_100g or 0) * float(factor))),
            'protein': round(float(Decimal(besin.protein_100g or 0) * factor), 1),
            'karbonhidrat': round(
                float(Decimal(besin.karbonhidrat_100g or 0) * factor), 1
            ),
            'yag': round(float(Decimal(besin.yag_100g or 0) * factor), 1),
            'dogrulanmis': bool(getattr(besin, 'is_verified', False)),
        })

    if not items:
        return None

    toplam = {
        'kalori': sum(i['kalori'] for i in items),
        'protein': round(sum(i['protein'] for i in items), 1),
        'karbonhidrat': round(sum(i['karbonhidrat'] for i in items), 1),
        'yag': round(sum(i['yag'] for i in items), 1),
    }
    baslik = str(raw.get('baslik') or '').strip()[:80] or 'Önerilen öğün'
    return {
        'type': 'ogun_ekle',
        'ogun_tipi': ogun_tipi,
        'baslik': baslik,
        'besinler': items,
        'toplam': toplam,
    }


def build_staple_foods_context(limit=16):
    """Öğün planlaması için doğrulanmış temel besinlerin 100 g değerlerini verir."""
    query = Q()
    for name in STAPLE_FOOD_NAMES:
        query |= Q(isim__iexact=name)
    try:
        rows = list(
            Besin.objects.filter(query)
            .order_by('-is_verified', '-quality_score', 'id')
            .values('isim', 'kalori_100g', 'protein_100g',
                    'karbonhidrat_100g', 'yag_100g')[:60]
        )
    except Exception:
        logger.warning('Temel besin context olusturulamadi.', exc_info=True)
        return ''

    seen = set()
    parts = []
    for row in rows:
        key = _norm(row['isim'])
        if key in seen:
            continue
        seen.add(key)
        parts.append(
            f"{row['isim']} ({row['kalori_100g']} kcal, "
            f"P {_fmt(row['protein_100g'])} / K {_fmt(row['karbonhidrat_100g'])} "
            f"/ Y {_fmt(row['yag_100g'])} g)"
        )
        if len(parts) >= limit:
            break

    if not parts:
        return ''
    return (
        'FitRehber besin veritabanından doğrulanmış 100 g değerleri '
        '(öneri yaparken sayıları bunlardan hesapla): '
        + ', '.join(parts) + '.'
    )
