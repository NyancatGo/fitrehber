from __future__ import annotations

import hashlib
import json
import unicodedata
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from urllib import error, request

from django.db import transaction
from django.utils import timezone

from .models import Besin, BesinAlias, BesinKaynakKaydi


OFF_PRODUCT_ENDPOINT = 'https://world.openfoodfacts.org/api/v2/product/{barcode}.json'
MAX_MAKRO = Decimal('9999.9')
MAX_MIKRO = Decimal('999999.9')


def _normalize_food_text(value):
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


def stage_manual_contribution(data, *, user=None, submitted_from='mobile'):
    normalized = normalize_manual_contribution(data)
    return _stage_normalized_record(
        normalized,
        raw_payload=dict(data),
        user=user,
        submitted_from=submitted_from,
    )


def barcode_lookup(barcode, *, user=None, submitted_from='mobile'):
    cleaned = _barcode_or_empty(barcode)
    if not cleaned:
        raise ValueError('Barkod 8-14 haneli rakamlardan olusmalidir.')

    existing = (
        Besin.objects
        .filter(barkod=cleaned)
        .prefetch_related('porsiyonlar', 'aliases')
        .first()
    )
    if existing:
        return {'status': 'found', 'besin': existing, 'kaynak': None, 'normalized': None}

    staged = (
        BesinKaynakKaydi.objects
        .filter(source_type='openfoodfacts', source_id=cleaned)
        .select_related('besin')
        .first()
    )
    if staged:
        status = 'promoted' if staged.besin_id else 'staged'
        return {'status': status, 'besin': staged.besin, 'kaynak': staged, 'normalized': staged.normalized_payload}

    raw = fetch_openfoodfacts_product(cleaned)
    if raw is None:
        return {'status': 'not_found', 'besin': None, 'kaynak': None, 'normalized': None}

    normalized = normalize_openfoodfacts_record(raw)
    if normalized is None:
        return {'status': 'not_found', 'besin': None, 'kaynak': None, 'normalized': None}

    kaynak, _, _ = _stage_normalized_record(
        normalized,
        raw_payload=raw,
        user=user,
        submitted_from=submitted_from,
    )
    if kaynak.quality_score >= 90 and kaynak.quality_status == 'good':
        besin = _promote_source_record(kaynak)
        return {'status': 'promoted', 'besin': besin, 'kaynak': kaynak, 'normalized': normalized}
    return {'status': 'staged', 'besin': None, 'kaynak': kaynak, 'normalized': normalized}


def normalize_manual_contribution(data):
    name = str(data.get('isim') or '').strip()
    if len(name) < 2:
        raise ValueError('Besin ismi en az 2 karakter olmalidir.')
    barcode = _barcode_or_empty(data.get('barkod'))
    source_id = barcode or _manual_source_id(data)
    normalized = _base_normalized_payload(data, source_id=source_id, source_type='manual')
    normalized['is_verified'] = False
    if barcode:
        normalized['barkod'] = barcode
    return normalized


def normalize_openfoodfacts_record(raw):
    nutriments = raw.get('nutriments') or {}
    code = _barcode_or_empty(raw.get('code') or raw.get('_id'))
    if not code:
        return None
    brand = str(raw.get('brands') or '').split(',')[0].strip()
    base_name = (
        str(raw.get('product_name_tr') or '').strip()
        or str(raw.get('product_name') or '').strip()
        or str(raw.get('product_name_en') or '').strip()
    )
    if not base_name:
        return None
    name = f"{brand} {base_name}".strip() if brand and brand.casefold() not in base_name.casefold() else base_name
    data = {
        'isim': name,
        'isim_ingilizce': str(raw.get('product_name_en') or raw.get('product_name') or '').strip(),
        'marka': brand,
        'barkod': code,
        'kalori_100g': _num(nutriments.get('energy-kcal_100g')) or round(_num(nutriments.get('energy_100g')) / 4.184, 1),
        'protein_100g': _num(nutriments.get('proteins_100g')),
        'karbonhidrat_100g': _num(nutriments.get('carbohydrates_100g')),
        'yag_100g': _num(nutriments.get('fat_100g')),
        'sodyum_100g': _num(nutriments.get('sodium_100g')) * 1000,
        'potasyum_100g': _num(nutriments.get('potassium_100g')) * 1000,
        'kolesterol_100g': _num(nutriments.get('cholesterol_100g')) * 1000,
        'lif_100g': _num(nutriments.get('fiber_100g')),
        'seker_100g': _num(nutriments.get('sugars_100g')),
        'doymus_yag_100g': _num(nutriments.get('saturated-fat_100g')),
    }
    normalized = _base_normalized_payload(data, source_id=code, source_type='openfoodfacts')
    normalized['barkod'] = code
    normalized['is_verified'] = False
    return normalized


def fetch_openfoodfacts_product(barcode):
    req = request.Request(
        OFF_PRODUCT_ENDPOINT.format(barcode=barcode),
        headers={'User-Agent': 'FitRehber/1.0 (https://fitrehber.com.tr/veri-kaynaklari/)'},
    )
    try:
        with request.urlopen(req, timeout=15) as response:
            data = json.loads(response.read().decode('utf-8'))
    except error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    if data.get('status') == 0:
        return None
    return data.get('product') or data


def _stage_normalized_record(normalized, *, raw_payload, user=None, submitted_from='mobile'):
    quality = _quality_result(normalized)
    durum = 'needs_review' if quality['status'] == 'needs_review' else 'staged'
    now = timezone.now()
    payload = {
        'source_type': normalized['source_type'],
        'source_id': normalized['kaynak_id'],
        'barkod': normalized.get('barkod'),
        'isim': normalized['isim'],
        'marka': normalized.get('marka') or '',
        'raw_payload': _json_safe(raw_payload),
        'normalized_payload': _json_safe(normalized),
        'quality_score': quality['score'],
        'quality_status': quality['status'],
        'quality_issues': quality['issues'],
        'durum': durum,
        'submitted_by': user if getattr(user, 'is_authenticated', False) else None,
        'submitted_from': submitted_from[:20],
        'updated_at': now,
    }
    existing = BesinKaynakKaydi.objects.filter(
        source_type=payload['source_type'],
        source_id=payload['source_id'],
    ).first()
    if existing is None:
        payload['created_at'] = now
        return BesinKaynakKaydi.objects.create(**payload), True, True

    changed = False
    for key, value in payload.items():
        if key in ('submitted_by', 'submitted_from') and getattr(existing, key, None):
            continue
        if getattr(existing, key) != value:
            setattr(existing, key, value)
            changed = True
    if existing.durum not in ('promoted', 'rejected') and existing.durum != durum:
        existing.durum = durum
        changed = True
    if changed:
        existing.save()
    return existing, False, changed


def _promote_source_record(kaynak):
    payload = dict(kaynak.normalized_payload or {})
    with transaction.atomic():
        existing = Besin.objects.filter(kaynak_id=payload.get('kaynak_id')).first()
        if existing is None and payload.get('barkod'):
            existing = Besin.objects.filter(barkod=payload['barkod']).first()
        if existing is None:
            existing = Besin.objects.create(
                isim=payload['isim'],
                isim_ingilizce=payload.get('isim_ingilizce') or '',
                marka=payload.get('marka') or None,
                barkod=payload.get('barkod'),
                kaynak_id=payload['kaynak_id'],
                kalori_100g=payload['kalori_100g'],
                protein_100g=payload['protein_100g'],
                karbonhidrat_100g=payload['karbonhidrat_100g'],
                yag_100g=payload['yag_100g'],
                sodyum_100g=payload.get('sodyum_100g'),
                potasyum_100g=payload.get('potasyum_100g'),
                kolesterol_100g=payload.get('kolesterol_100g'),
                lif_100g=payload.get('lif_100g'),
                seker_100g=payload.get('seker_100g'),
                doymus_yag_100g=payload.get('doymus_yag_100g'),
                is_verified=False,
                quality_score=kaynak.quality_score,
                quality_status=kaynak.quality_status,
                source_type=payload['source_type'],
                updated_at=timezone.now(),
            )
        _ensure_alias(existing, payload['isim'])
        kaynak.besin = existing
        kaynak.durum = 'promoted'
        kaynak.reviewed_at = timezone.now()
        kaynak.updated_at = timezone.now()
        kaynak.save()
        return existing


def _ensure_alias(besin, name):
    normalized = _normalize_food_text(name)
    if not normalized:
        return
    if BesinAlias.objects.filter(besin=besin, normalized=normalized).exists():
        return
    BesinAlias.objects.create(
        besin=besin,
        isim=name[:160],
        normalized=normalized[:180],
        source='auto',
        created_at=timezone.now(),
    )


def _base_normalized_payload(data, *, source_id, source_type):
    calories = _calorie(data.get('kalori_100g'))
    if calories <= 0:
        raise ValueError('Kalori 0dan buyuk olmalidir.')
    return {
        'kaynak_id': str(source_id)[:64],
        'isim': str(data.get('isim') or '').strip()[:150],
        'isim_ingilizce': str(data.get('isim_ingilizce') or '').strip()[:120],
        'marka': (str(data.get('marka') or '').strip()[:100] or None),
        'barkod': _barcode_or_empty(data.get('barkod')) or None,
        'kalori_100g': calories,
        'protein_100g': _dec(data.get('protein_100g'), MAX_MAKRO),
        'karbonhidrat_100g': _dec(data.get('karbonhidrat_100g'), MAX_MAKRO),
        'yag_100g': _dec(data.get('yag_100g'), MAX_MAKRO),
        'sodyum_100g': _dec(data.get('sodyum_100g'), MAX_MIKRO),
        'potasyum_100g': _dec(data.get('potasyum_100g'), MAX_MIKRO),
        'kolesterol_100g': _dec(data.get('kolesterol_100g'), MAX_MIKRO),
        'lif_100g': _dec(data.get('lif_100g'), MAX_MIKRO),
        'seker_100g': _dec(data.get('seker_100g'), MAX_MIKRO),
        'doymus_yag_100g': _dec(data.get('doymus_yag_100g'), MAX_MIKRO),
        'is_verified': False,
        'source_type': source_type,
    }


def _quality_result(record):
    issues = []
    calories = Decimal(str(record['kalori_100g']))
    protein = Decimal(str(record['protein_100g']))
    carbs = Decimal(str(record['karbonhidrat_100g']))
    fat = Decimal(str(record['yag_100g']))
    macro_sum = protein + carbs + fat
    if len(record['isim'].strip()) < 2:
        issues.append(_issue('error', 'name_too_short', record, 'name is too short'))
    if macro_sum > Decimal('105.0'):
        issues.append(_issue('critical', 'macro_sum_over_100g', record, f'macro_sum={macro_sum}g'))
    if calories >= Decimal('50') and macro_sum == 0:
        issues.append(_issue('error', 'calories_without_macros', record, 'calories exist but macros are zero'))
    if calories > Decimal('950'):
        issues.append(_issue('critical', 'calories_over_physical_limit', record, f'calories={calories}'))
    sugar = Decimal(str(record.get('seker_100g') or 0))
    sat_fat = Decimal(str(record.get('doymus_yag_100g') or 0))
    if sugar > carbs + Decimal('0.5'):
        issues.append(_issue('error', 'sugar_over_carbs', record, f'sugar={sugar} carbs={carbs}'))
    if sat_fat > fat + Decimal('0.5'):
        issues.append(_issue('error', 'saturated_fat_over_fat', record, f'saturated_fat={sat_fat} fat={fat}'))
    score = 100
    for item in issues:
        score -= {'info': 3, 'warning': 15, 'error': 45, 'critical': 80}.get(item['severity'], 0)
    score = max(0, min(100, score))
    status = 'needs_review' if any(i['severity'] in ('warning', 'error', 'critical') for i in issues) or score < 85 else 'good'
    return {'score': score, 'status': status, 'issues': issues}


def _issue(severity, code, record, detail):
    return {
        'severity': severity,
        'code': code,
        'kaynak_id': record.get('kaynak_id', ''),
        'isim': record.get('isim', ''),
        'detail': detail,
        'source': record.get('source_type', ''),
    }


def _manual_source_id(data):
    parts = [
        str(data.get('isim') or '').strip().casefold(),
        str(data.get('marka') or '').strip().casefold(),
        str(data.get('kalori_100g') or ''),
        str(data.get('protein_100g') or ''),
        str(data.get('karbonhidrat_100g') or ''),
        str(data.get('yag_100g') or ''),
    ]
    return 'manual:' + hashlib.sha1('|'.join(parts).encode('utf-8')).hexdigest()[:24]


def _barcode_or_empty(value):
    text = str(value or '').strip()
    return text if text.isdigit() and 8 <= len(text) <= 14 else ''


def _dec(value, max_value):
    try:
        d = Decimal(str(value if value is not None else 0)).quantize(
            Decimal('0.1'), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError):
        return Decimal('0.0')
    if not d.is_finite() or d < 0:
        return Decimal('0.0')
    return d if d <= max_value else max_value


def _calorie(value):
    try:
        k = int(round(float(value or 0)))
    except (TypeError, ValueError):
        return 0
    return max(0, min(k, 2147483647))


def _num(value):
    try:
        return float(str(value or 0).replace(',', '.'))
    except (TypeError, ValueError):
        return 0.0


def _json_safe(value):
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if hasattr(value, 'as_tuple'):
        return float(value)
    return value
