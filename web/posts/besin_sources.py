"""External food source staging and promotion helpers."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
from pathlib import Path

import requests
from django.db import transaction
from django.utils import timezone

from .besin_import import parse_food, seed_portions_for_food, sync_aliases_for_food
from .besin_quality import quality_result_for_record
from .models import (
    BESIN_KALITE_INCELEME,
    KAYNAK_KAYDI_AKTARILDI,
    KAYNAK_KAYDI_BEKLEMEDE,
    KAYNAK_KAYDI_INCELEME,
    KAYNAK_TIPI_MANUAL,
    KAYNAK_TIPI_OPENFOODFACTS,
    KAYNAK_TIPI_USDA,
    Besin,
    BesinAlias,
    BesinKaynakKaydi,
    BesinPorsiyon,
)


OFF_PRODUCT_ENDPOINT = 'https://world.openfoodfacts.org/api/v2/product/{barcode}.json'
USDA_SEARCH_ENDPOINT = 'https://api.nal.usda.gov/fdc/v1/foods/search'
SOURCE_FIELD_NAMES = {field.name for field in BesinKaynakKaydi._meta.fields}


def load_source_rows(path, *, limit=None):
    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(str(source))

    rows = []
    if source.suffix == '.gz' or source.name.endswith('.jsonl.gz'):
        opener = gzip.open
        mode = 'rt'
    else:
        opener = open
        mode = 'r'

    if source.name.endswith('.jsonl') or source.name.endswith('.jsonl.gz'):
        with opener(source, mode, encoding='utf-8', errors='replace') as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                rows.append(json.loads(line))
                if limit and len(rows) >= limit:
                    break
        return rows

    with opener(source, mode, encoding='utf-8') as fh:
        data = json.load(fh)
    if not isinstance(data, list):
        raise ValueError('Source JSON must be a list.')
    return data[:limit] if limit else data


def normalize_openfoodfacts_record(raw):
    if 'kalori100g' in raw:
        candidate = dict(raw)
    else:
        candidate = _off_raw_to_fitrehber(raw)
    parsed = parse_food(candidate)
    if parsed is None:
        return None
    parsed['source_type'] = KAYNAK_TIPI_OPENFOODFACTS
    return parsed


def normalize_manual_contribution(data):
    name = str(data.get('isim') or data.get('name') or '').strip()
    if len(name) < 2:
        raise ValueError('Besin ismi en az 2 karakter olmalidir.')

    brand = str(data.get('marka') or data.get('brand') or '').strip()
    barcode = _digits_or_empty(data.get('barkod') or data.get('barcode'))
    source_id = _manual_source_id(name=name, brand=brand, barcode=barcode, data=data)
    candidate = {
        'id': source_id,
        'isim': name,
        'brand': brand,
        'kalori100g': data.get('kalori_100g', data.get('kalori100g')),
        'protein100g': data.get('protein_100g', data.get('protein100g')),
        'karbonhidrat100g': data.get('karbonhidrat_100g', data.get('karbonhidrat100g')),
        'yag100g': data.get('yag_100g', data.get('yag100g')),
        'sodyum100g': data.get('sodyum_100g', data.get('sodyum100g')),
        'potasyum100g': data.get('potasyum_100g', data.get('potasyum100g')),
        'kolesterol100g': data.get('kolesterol_100g', data.get('kolesterol100g')),
        'lif100g': data.get('lif_100g', data.get('lif100g')),
        'seker100g': data.get('seker_100g', data.get('seker100g')),
        'doymus_yag100g': data.get('doymus_yag_100g', data.get('doymus_yag100g')),
        'isVerified': False,
    }
    parsed = parse_food(candidate)
    if parsed is None:
        raise ValueError('Besin degerleri gecersiz veya kalori 0.')
    parsed['source_type'] = KAYNAK_TIPI_MANUAL
    parsed['is_verified'] = False
    if barcode:
        parsed['barkod'] = barcode
    return parsed


def stage_manual_contribution(data, *, submitted_by=None, submitted_from='web', dry_run=False):
    normalized = normalize_manual_contribution(data)
    raw_payload = _json_safe(dict(data))
    return _stage_normalized_record(
        normalized,
        raw_payload=raw_payload,
        submitted_by=submitted_by,
        submitted_from=submitted_from,
        dry_run=dry_run,
    )


def normalize_usda_record(raw):
    fdc_id = str(raw.get('fdcId') or raw.get('fdc_id') or '').strip()
    name = str(raw.get('description') or '').strip()
    if not fdc_id or not name:
        return None

    nutrients = _usda_nutrients(raw.get('foodNutrients') or [])
    data_type = str(raw.get('dataType') or '').strip()
    brand = str(raw.get('brandOwner') or raw.get('brandName') or '').strip()
    candidate = {
        'id': f'usda:{fdc_id}',
        'isim': name,
        'isim_ingilizce': name,
        'brand': brand,
        'kalori100g': nutrients.get('1008') or nutrients.get('2047') or nutrients.get('2048'),
        'protein100g': nutrients.get('1003'),
        'karbonhidrat100g': nutrients.get('1005'),
        'yag100g': nutrients.get('1004'),
        'sodyum100g': nutrients.get('1093'),
        'potasyum100g': nutrients.get('1092'),
        'kolesterol100g': nutrients.get('1253'),
        'lif100g': nutrients.get('1079'),
        'seker100g': nutrients.get('2000') or nutrients.get('1063'),
        'doymus_yag100g': nutrients.get('1258'),
        'isVerified': data_type in ('Foundation', 'SR Legacy'),
    }
    parsed = parse_food(candidate)
    if parsed is None:
        return None
    parsed['source_type'] = KAYNAK_TIPI_USDA
    parsed['barkod'] = None
    return parsed


def ingest_usda_records(rows, *, dry_run=False):
    stats = {'toplam': 0, 'gecersiz': 0, 'yeni': 0, 'guncellenen': 0, 'degismeyen': 0}
    for raw in rows:
        stats['toplam'] += 1
        normalized = normalize_usda_record(raw)
        if normalized is None:
            stats['gecersiz'] += 1
            continue
        _, created, changed = _stage_normalized_record(
            normalized,
            raw_payload=_json_safe(raw),
            dry_run=dry_run,
        )
        if created:
            stats['yeni'] += 1
        elif changed:
            stats['guncellenen'] += 1
        else:
            stats['degismeyen'] += 1
    return stats


def fetch_usda_search_results(query, *, api_key=None, data_types=None, page_size=25):
    key = api_key or os.environ.get('USDA_API_KEY') or os.environ.get('FDC_API_KEY')
    if not key:
        raise ValueError('USDA_API_KEY ayarlanmamis.')
    payload = {
        'query': query,
        'pageSize': max(1, min(int(page_size or 25), 200)),
        'api_key': key,
    }
    if data_types:
        payload['dataType'] = list(data_types)
    response = requests.post(USDA_SEARCH_ENDPOINT, json=payload, timeout=20)
    response.raise_for_status()
    return response.json().get('foods') or []


def stage_openfoodfacts_barcode(barcode, *, submitted_by=None, submitted_from='api', dry_run=False):
    cleaned = _digits_or_empty(barcode)
    if not cleaned:
        raise ValueError('Barkod yalniz rakamlardan olusmalidir.')

    existing = Besin.objects.filter(barkod=cleaned).first()
    if existing:
        return {'status': 'found', 'besin': existing, 'kaynak': None, 'normalized': None}

    staged = BesinKaynakKaydi.objects.filter(
        source_type=KAYNAK_TIPI_OPENFOODFACTS,
        source_id=cleaned,
    ).first()
    if staged:
        return {'status': 'staged', 'besin': staged.besin, 'kaynak': staged, 'normalized': staged.normalized_payload}

    raw = fetch_openfoodfacts_product(cleaned)
    if raw is None:
        return {'status': 'not_found', 'besin': None, 'kaynak': None, 'normalized': None}

    normalized = normalize_openfoodfacts_record(raw)
    if normalized is None:
        return {'status': 'not_found', 'besin': None, 'kaynak': None, 'normalized': None}

    kaynak, _, _ = _stage_normalized_record(
        normalized,
        raw_payload=_json_safe(raw),
        submitted_by=submitted_by,
        submitted_from=submitted_from,
        dry_run=dry_run,
    )
    return {'status': 'staged', 'besin': None, 'kaynak': kaynak, 'normalized': normalized}


def fetch_openfoodfacts_product(barcode):
    response = requests.get(
        OFF_PRODUCT_ENDPOINT.format(barcode=barcode),
        headers={'User-Agent': 'FitRehber/1.0 (https://fitrehber.com.tr/veri-kaynaklari/)'},
        timeout=15,
    )
    if response.status_code == 404:
        return None
    response.raise_for_status()
    data = response.json()
    if data.get('status') == 0:
        return None
    return data.get('product') or data


def _stage_normalized_record(normalized, *, raw_payload, submitted_by=None, submitted_from='', dry_run=False):
    result = quality_result_for_record(normalized)
    durum = KAYNAK_KAYDI_INCELEME if result['status'] == BESIN_KALITE_INCELEME else KAYNAK_KAYDI_BEKLEMEDE
    payload = {
        'source_type': normalized['source_type'],
        'source_id': normalized['kaynak_id'],
        'barkod': normalized.get('barkod'),
        'isim': normalized['isim'],
        'marka': normalized.get('marka') or '',
        'raw_payload': _json_safe(raw_payload),
        'normalized_payload': _json_safe(normalized),
        'quality_score': result['score'],
        'quality_status': result['status'],
        'quality_issues': result['issues'],
        'durum': durum,
    }
    if 'submitted_by' in SOURCE_FIELD_NAMES:
        payload['submitted_by'] = submitted_by if getattr(submitted_by, 'is_authenticated', False) else None
    if 'submitted_from' in SOURCE_FIELD_NAMES:
        payload['submitted_from'] = str(submitted_from or '')[:20]

    existing = BesinKaynakKaydi.objects.filter(
        source_type=payload['source_type'],
        source_id=payload['source_id'],
    ).first()
    if existing is None:
        if dry_run:
            return None, True, False
        return BesinKaynakKaydi.objects.create(**_source_fields(payload)), True, True

    changed = False
    for key, value in _source_fields(payload).items():
        if key in ('submitted_by', 'submitted_from') and getattr(existing, key, None):
            continue
        if getattr(existing, key) != value:
            setattr(existing, key, value)
            changed = True
    if existing.durum not in (KAYNAK_KAYDI_AKTARILDI, 'rejected') and existing.durum != durum:
        existing.durum = durum
        changed = True
    if changed and not dry_run:
        existing.save()
    return existing, False, changed


def ingest_openfoodfacts_records(rows, *, dry_run=False):
    stats = {'toplam': 0, 'gecersiz': 0, 'yeni': 0, 'guncellenen': 0, 'degismeyen': 0}
    for raw in rows:
        stats['toplam'] += 1
        normalized = normalize_openfoodfacts_record(raw)
        if normalized is None:
            stats['gecersiz'] += 1
            continue

        result = quality_result_for_record(normalized)
        durum = KAYNAK_KAYDI_INCELEME if result['status'] == BESIN_KALITE_INCELEME else KAYNAK_KAYDI_BEKLEMEDE
        source_id = normalized['kaynak_id']
        payload = {
            'source_type': KAYNAK_TIPI_OPENFOODFACTS,
            'source_id': source_id,
            'barkod': normalized.get('barkod'),
            'isim': normalized['isim'],
            'marka': normalized.get('marka') or '',
            'raw_payload': _json_safe(raw),
            'normalized_payload': _json_safe(normalized),
            'quality_score': result['score'],
            'quality_status': result['status'],
            'quality_issues': result['issues'],
        }

        existing = BesinKaynakKaydi.objects.filter(
            source_type=KAYNAK_TIPI_OPENFOODFACTS,
            source_id=source_id,
        ).first()
        if existing is None:
            stats['yeni'] += 1
            if not dry_run:
                BesinKaynakKaydi.objects.create(**payload, durum=durum)
            continue

        changed = False
        for key, value in payload.items():
            if getattr(existing, key) != value:
                setattr(existing, key, value)
                changed = True
        if existing.durum not in (KAYNAK_KAYDI_AKTARILDI, 'rejected') and existing.durum != durum:
            existing.durum = durum
            changed = True
        if changed:
            stats['guncellenen'] += 1
            if not dry_run:
                existing.save()
        else:
            stats['degismeyen'] += 1
    return stats


def promote_source_records(*, min_score=85, limit=None, dry_run=False, queryset=None, reviewed_by=None):
    if queryset is not None:
        qs = queryset.filter(durum=KAYNAK_KAYDI_BEKLEMEDE, quality_score__gte=min_score)
    else:
        qs = (
            BesinKaynakKaydi.objects
            .filter(durum=KAYNAK_KAYDI_BEKLEMEDE, quality_score__gte=min_score)
            .order_by('-quality_score', 'id')
        )
    if limit:
        qs = qs[:limit]

    stats = {'toplam': 0, 'aktarilan': 0, 'baglanan': 0, 'atlanan': 0}
    for kaynak in qs:
        stats['toplam'] += 1
        issues = kaynak.quality_issues or []
        if any(issue.get('severity') in ('error', 'critical') for issue in issues):
            stats['atlanan'] += 1
            continue

        payload = dict(kaynak.normalized_payload or {})
        if not payload:
            stats['atlanan'] += 1
            continue

        with transaction.atomic():
            besin = _find_existing_food(payload)
            created = False
            if besin is None:
                created = True
                stats['aktarilan'] += 1
                if not dry_run:
                    besin = Besin.objects.create(**_food_fields(payload, kaynak))
            else:
                stats['baglanan'] += 1
                if not dry_run:
                    _touch_quality_fields(besin, kaynak)

            if not dry_run and besin is not None:
                seed_portions_for_food(besin, BesinPorsiyon)
                sync_aliases_for_food(besin, BesinAlias)
                kaynak.besin = besin
                kaynak.durum = KAYNAK_KAYDI_AKTARILDI
                update_fields = ['besin', 'durum', 'updated_at']
                if 'reviewed_by' in SOURCE_FIELD_NAMES:
                    kaynak.reviewed_by = reviewed_by if getattr(reviewed_by, 'is_authenticated', False) else None
                    kaynak.reviewed_at = timezone.now()
                    update_fields.extend(['reviewed_by', 'reviewed_at'])
                kaynak.save(update_fields=update_fields)
    return stats


def _food_fields(payload, kaynak):
    fields = {
        key: payload[key]
        for key in (
            'isim', 'isim_ingilizce', 'marka', 'barkod', 'kaynak_id',
            'kalori_100g', 'protein_100g', 'karbonhidrat_100g', 'yag_100g',
            'sodyum_100g', 'potasyum_100g', 'kolesterol_100g',
            'lif_100g', 'seker_100g', 'doymus_yag_100g', 'is_verified',
            'source_type',
        )
        if key in payload
    }
    fields['quality_score'] = kaynak.quality_score
    fields['quality_status'] = kaynak.quality_status
    return fields


def _touch_quality_fields(besin, kaynak):
    changed = False
    for field, value in (
        ('quality_score', kaynak.quality_score),
        ('quality_status', kaynak.quality_status),
        ('source_type', kaynak.source_type if not besin.source_type else besin.source_type),
    ):
        if getattr(besin, field) != value:
            setattr(besin, field, value)
            changed = True
    if changed:
        besin.save(update_fields=['quality_score', 'quality_status', 'source_type', 'updated_at'])


def _find_existing_food(payload):
    kid = payload.get('kaynak_id')
    barkod = payload.get('barkod')
    if kid:
        found = Besin.objects.filter(kaynak_id=kid).first()
        if found:
            return found
    if barkod:
        return Besin.objects.filter(barkod=barkod).first()
    return None


def _off_raw_to_fitrehber(raw):
    nutriments = raw.get('nutriments') or {}
    code = str(raw.get('code') or raw.get('_id') or '').strip()
    brand = _first_brand(raw.get('brands') or '')
    base_name = (
        str(raw.get('product_name_tr') or '').strip()
        or str(raw.get('product_name') or '').strip()
        or str(raw.get('product_name_en') or '').strip()
    )
    name = f"{brand} {base_name}".strip() if brand and brand.casefold() not in base_name.casefold() else base_name
    kcal = _num(nutriments.get('energy-kcal_100g'))
    if kcal <= 0:
        kcal = round(_num(nutriments.get('energy_100g')) / 4.184, 1)
    return {
        'id': code,
        'isim': name,
        'isim_ingilizce': str(raw.get('product_name_en') or raw.get('product_name') or '').strip(),
        'brand': brand,
        'kalori100g': kcal,
        'protein100g': _num(nutriments.get('proteins_100g')),
        'karbonhidrat100g': _num(nutriments.get('carbohydrates_100g')),
        'yag100g': _num(nutriments.get('fat_100g')),
        'sodyum100g': _num(nutriments.get('sodium_100g')) * 1000,
        'potasyum100g': _num(nutriments.get('potassium_100g')) * 1000,
        'kolesterol100g': _num(nutriments.get('cholesterol_100g')) * 1000,
        'lif100g': _num(nutriments.get('fiber_100g')),
        'seker100g': _num(nutriments.get('sugars_100g')),
        'doymus_yag100g': _num(nutriments.get('saturated-fat_100g')),
        'isVerified': False,
    }


def _first_brand(value):
    first = str(value or '').split(',')[0].strip()
    return first[:100]


def _num(value):
    try:
        return float(str(value or 0).replace(',', '.'))
    except (TypeError, ValueError):
        return 0.0


def _digits_or_empty(value):
    text = str(value or '').strip()
    return text if text.isdigit() and 8 <= len(text) <= 14 else ''


def _manual_source_id(*, name, brand, barcode, data):
    if barcode:
        return barcode
    parts = [
        str(name or '').strip().casefold(),
        str(brand or '').strip().casefold(),
        str(data.get('kalori_100g', data.get('kalori100g', ''))),
        str(data.get('protein_100g', data.get('protein100g', ''))),
        str(data.get('karbonhidrat_100g', data.get('karbonhidrat100g', ''))),
        str(data.get('yag_100g', data.get('yag100g', ''))),
    ]
    digest = hashlib.sha1('|'.join(parts).encode('utf-8')).hexdigest()[:24]
    return f'manual:{digest}'


def _usda_nutrients(items):
    values = {}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        nutrient = item.get('nutrient')
        nutrient_id = (
            item.get('nutrientId')
            or item.get('nutrientNumber')
            or (nutrient or {}).get('id')
            or (nutrient or {}).get('number')
            or (nutrient or {}).get('nutrientNumber')
        )
        amount = item.get('amount', item.get('value'))
        if nutrient_id is None or amount is None:
            continue
        values[str(nutrient_id)] = amount
    return values


def _source_fields(payload):
    return {key: value for key, value in payload.items() if key in SOURCE_FIELD_NAMES}


def _json_safe(value):
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if hasattr(value, 'as_tuple'):
        return float(value)
    return value
