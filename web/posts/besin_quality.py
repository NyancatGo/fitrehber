"""Food data quality audit helpers for the canonical Besin dataset.

V1 scope is intentionally mechanical: catch broken, duplicate, impossible or
highly suspicious records before we expand the database with more sources.
Exact nutritional truth still needs source-level review, but this gives us a
repeatable first gate for every import.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass, asdict
from decimal import Decimal
import json
import os
import unicodedata

from .besin_import import DATA_FILES, parse_food


SEVERITY_ORDER = {'info': 0, 'warning': 1, 'error': 2, 'critical': 3}
QUALITY_PENALTIES = {
    'info': 3,
    'warning': 15,
    'error': 45,
    'critical': 80,
}

MANUAL_REVIEW_SOURCE_IDS = {
    '8691520103122': 'Open Food Facts source has date-like brand/name fields and non-readable nutrition images.',
    '8692806085569': 'Open Food Facts source has no product images and calorie/fat values conflict.',
    '8696646205651': 'Open Food Facts nutrition image is unreadable and calorie/macro values conflict.',
}


@dataclass(frozen=True)
class FoodQualityIssue:
    severity: str
    code: str
    kaynak_id: str
    isim: str
    detail: str
    source: str = ''

    def as_dict(self):
        return asdict(self)


def audit_json_foods(data_dir):
    """Audit posts/data JSON files and return a structured report dict."""
    raw_rows = _load_raw_rows(data_dir)
    records = []
    issues = []

    for source, index, raw in raw_rows:
        parsed = parse_food(raw)
        if parsed is None:
            issues.append(FoodQualityIssue(
                'error',
                'invalid_or_skipped_record',
                str(raw.get('id') or ''),
                str(raw.get('isim') or ''),
                f'{source}#{index} cannot be imported by parse_food',
                source,
            ))
            continue
        record = dict(parsed)
        record['_source'] = source
        record['_index'] = index
        records.append(record)
        issues.extend(_audit_record(record))

    issues.extend(_audit_duplicates(records))
    return _build_report(records, issues, raw_count=len(raw_rows), source='json')


def audit_db_foods(queryset):
    """Audit Besin queryset rows and return a structured report dict."""
    records = []
    for obj in queryset:
        records.append(record_from_besin(obj))

    issues = []
    for record in records:
        issues.extend(_audit_record(record))
    issues.extend(_audit_duplicates(records))
    return _build_report(records, issues, raw_count=len(records), source='db')


def normalize_food_text(value):
    """Search/index normalization shared by alias, web search and mobile sync."""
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


def record_from_besin(obj):
    return {
        'kaynak_id': obj.kaynak_id or '',
        'isim': obj.isim or '',
        'isim_ingilizce': getattr(obj, 'isim_ingilizce', '') or '',
        'marka': obj.marka or None,
        'barkod': obj.barkod or None,
        'kalori_100g': int(obj.kalori_100g or 0),
        'protein_100g': Decimal(str(obj.protein_100g or 0)),
        'karbonhidrat_100g': Decimal(str(obj.karbonhidrat_100g or 0)),
        'yag_100g': Decimal(str(obj.yag_100g or 0)),
        'sodyum_100g': _nullable_decimal(obj.sodyum_100g),
        'potasyum_100g': _nullable_decimal(obj.potasyum_100g),
        'kolesterol_100g': _nullable_decimal(obj.kolesterol_100g),
        'lif_100g': _nullable_decimal(obj.lif_100g),
        'seker_100g': _nullable_decimal(obj.seker_100g),
        'doymus_yag_100g': _nullable_decimal(obj.doymus_yag_100g),
        'is_verified': bool(obj.is_verified),
        '_source': getattr(obj, 'source_type', '') or 'db',
        '_index': getattr(obj, 'id', ''),
    }


def quality_result_for_record(record):
    issues = _audit_record(record)
    score = score_quality(issues)
    status = status_for_quality(score, issues, is_verified=bool(record.get('is_verified')))
    return {
        'score': score,
        'status': status,
        'issues': [issue.as_dict() for issue in issues],
    }


def score_quality(issues):
    score = 100
    for issue in issues:
        severity = issue.severity if isinstance(issue, FoodQualityIssue) else issue.get('severity', 'info')
        score -= QUALITY_PENALTIES.get(severity, 0)
    return max(0, min(100, score))


def status_for_quality(score, issues, *, is_verified=False):
    severities = [
        issue.severity if isinstance(issue, FoodQualityIssue) else issue.get('severity')
        for issue in issues
    ]
    if any(sev in ('critical', 'error') for sev in severities):
        return 'needs_review'
    if score < 85 or 'warning' in severities:
        return 'needs_review'
    return 'verified' if is_verified else 'good'


def render_report_text(report, *, limit=10):
    lines = [
        f"Food quality audit ({report['source']})",
        f"raw_records={report['raw_count']} importable_records={report['record_count']}",
        "severity_counts=" + ", ".join(
            f"{k}:{v}" for k, v in sorted(report['severity_counts'].items())
        ),
        "top_issue_codes=" + ", ".join(
            f"{item['code']}:{item['count']}" for item in report['top_issue_codes'][:12]
        ),
        "",
    ]

    by_code = defaultdict(list)
    for issue in report['issues']:
        by_code[issue['code']].append(issue)

    for code, count in report['issue_counts'].most_common():
        lines.append(f"[{code}] count={count}")
        for issue in by_code[code][:limit]:
            source = f" source={issue['source']}" if issue.get('source') else ''
            lines.append(
                f"  - {issue['severity']} id={_safe_display(issue['kaynak_id'])} "
                f"name={_safe_display(issue['isim'])}{source} :: {_safe_display(issue['detail'])}"
            )
        lines.append("")

    if not report['issues']:
        lines.append("No issues found.")
    return "\n".join(lines).rstrip()


def report_to_json(report):
    payload = dict(report)
    payload['issue_counts'] = dict(report['issue_counts'])
    return json.dumps(payload, ensure_ascii=True, indent=2)


def _safe_display(value):
    return str(value).encode('ascii', errors='backslashreplace').decode('ascii')


def has_blocking_issues(report, fail_level):
    if fail_level == 'none':
        return False
    threshold = SEVERITY_ORDER[fail_level]
    return any(SEVERITY_ORDER[i['severity']] >= threshold for i in report['issues'])


def _load_raw_rows(data_dir):
    rows = []
    for fname in DATA_FILES:
        path = os.path.join(data_dir, fname)
        if not os.path.exists(path):
            continue
        with open(path, encoding='utf-8') as fh:
            for index, raw in enumerate(json.load(fh), start=1):
                rows.append((fname, index, raw))
    return rows


def _audit_record(record):
    issues = []
    kid = record['kaynak_id']
    isim = record['isim']
    source = record.get('_source', '')

    if len(isim.strip()) < 2:
        issues.append(_issue('error', 'name_too_short', record, 'name is too short'))
    if _looks_placeholder(isim):
        issues.append(_issue('warning', 'name_placeholder', record, 'name looks generic or placeholder-like'))

    calories = Decimal(str(record['kalori_100g']))
    protein = _decimal(record['protein_100g'])
    carbs = _decimal(record['karbonhidrat_100g'])
    fat = _decimal(record['yag_100g'])
    macro_sum = protein + carbs + fat
    fiber = _decimal(record.get('lif_100g'))
    macro_energy_options = [
        protein * Decimal('4') + carbs * Decimal('4') + fat * Decimal('9')
    ]
    # Some sources store carbohydrate including fiber (USDA-like), while EU/TR
    # labels usually list carbohydrate excluding fiber. Use the closer energy
    # estimate to avoid false positives on spices, cocoa, coffee and nuts.
    if fiber > 0 and carbs >= fiber:
        net_carbs = carbs - fiber
        macro_energy_options.append(
            protein * Decimal('4') + net_carbs * Decimal('4') + fat * Decimal('9')
        )
        macro_energy_options.append(
            protein * Decimal('4') + net_carbs * Decimal('4') + fat * Decimal('9') + fiber * Decimal('2')
        )
    if fiber > 0:
        macro_energy_options.append(
            protein * Decimal('4') + carbs * Decimal('4') + fat * Decimal('9') + fiber * Decimal('2')
        )
    macro_energy = min(macro_energy_options, key=lambda energy: abs(calories - energy))

    for field in ('protein_100g', 'karbonhidrat_100g', 'yag_100g'):
        value = _decimal(record[field])
        if value > Decimal('100.0'):
            issues.append(_issue('critical', 'macro_over_100g', record, f'{field}={value} > 100g'))

    if macro_sum > Decimal('105.0'):
        issues.append(_issue('critical', 'macro_sum_over_100g', record, f'macro_sum={macro_sum}g'))

    if calories > Decimal('950'):
        issues.append(_issue('critical', 'calories_over_physical_limit', record, f'calories={calories}'))
    elif calories > Decimal('900'):
        issues.append(_issue('warning', 'calories_over_900', record, f'calories={calories}'))

    if calories >= Decimal('50') and macro_sum == 0:
        issues.append(_issue('error', 'calories_without_macros', record, f'calories={calories} but macros are zero'))

    if calories > 0 and macro_energy > 0:
        diff = abs(calories - macro_energy)
        ratio = diff / max(calories, macro_energy)
        if _is_polyol_likely(record, carbs=carbs, sugar=sugar_hint(record), calories=calories):
            if diff >= Decimal('80') and ratio >= Decimal('0.30'):
                issues.append(_issue(
                    'info',
                    'possible_polyol_energy',
                    record,
                    f'calories={calories} macro_energy={macro_energy.quantize(Decimal("0.1"))}',
                ))
        elif _is_unlisted_fiber_likely(record, calories=calories, macro_energy=macro_energy):
            if diff >= Decimal('80') and ratio >= Decimal('0.30'):
                issues.append(_issue(
                    'info',
                    'possible_unlisted_fiber_energy',
                    record,
                    f'calories={calories} macro_energy={macro_energy.quantize(Decimal("0.1"))}',
                ))
        elif record['kaynak_id'] in MANUAL_REVIEW_SOURCE_IDS:
            if diff >= Decimal('80') and ratio >= Decimal('0.30'):
                issues.append(_issue(
                    'info',
                    'manual_review_required_macro_energy',
                    record,
                    MANUAL_REVIEW_SOURCE_IDS[record['kaynak_id']],
                ))
        elif diff >= Decimal('150') and ratio >= Decimal('0.45'):
            issues.append(_issue(
                'error',
                'macro_energy_mismatch_severe',
                record,
                f'calories={calories} macro_energy={macro_energy.quantize(Decimal("0.1"))}',
            ))
        elif diff >= Decimal('80') and ratio >= Decimal('0.30'):
            issues.append(_issue(
                'warning',
                'macro_energy_mismatch',
                record,
                f'calories={calories} macro_energy={macro_energy.quantize(Decimal("0.1"))}',
            ))

    sugar = _decimal(record.get('seker_100g'))
    sat_fat = _decimal(record.get('doymus_yag_100g'))
    sodium = _decimal(record.get('sodyum_100g'))
    potassium = _decimal(record.get('potasyum_100g'))
    cholesterol = _decimal(record.get('kolesterol_100g'))

    if sugar > carbs + Decimal('0.5'):
        issues.append(_issue('error', 'sugar_over_carbs', record, f'sugar={sugar} carbs={carbs}'))
    if sat_fat > fat + Decimal('0.5'):
        issues.append(_issue('error', 'saturated_fat_over_fat', record, f'saturated_fat={sat_fat} fat={fat}'))
    if sodium > Decimal('40000'):
        issues.append(_issue('error', 'sodium_extreme', record, f'sodium={sodium}mg'))
    elif sodium > Decimal('15000'):
        if _is_sodium_concentrated_product(record):
            issues.append(_issue('info', 'sodium_high_concentrated_product', record, f'sodium={sodium}mg'))
        else:
            issues.append(_issue('warning', 'sodium_high', record, f'sodium={sodium}mg'))
    if potassium > Decimal('10000'):
        issues.append(_issue('warning', 'potassium_high', record, f'potassium={potassium}mg'))
    if cholesterol > Decimal('1500'):
        issues.append(_issue('warning', 'cholesterol_high', record, f'cholesterol={cholesterol}mg'))

    if source == 'foods_brands_tr.json':
        barkod = record.get('barkod')
        if not barkod:
            issues.append(_issue('error', 'branded_without_barcode', record, 'branded source has no barcode'))
        if not record.get('marka'):
            issues.append(_issue('info', 'brand_missing', record, 'brand is empty in branded source'))

    # Keep variables referenced for easier debug in inspect sessions.
    _ = kid
    return issues


def _audit_duplicates(records):
    issues = []
    by_source_id = defaultdict(list)
    by_barcode = defaultdict(list)
    by_generic_name = defaultdict(list)
    by_brand_name = defaultdict(list)

    for record in records:
        by_source_id[record['kaynak_id']].append(record)
        if record.get('barkod'):
            by_barcode[record['barkod']].append(record)
        name_key = _norm(record['isim'])
        if record.get('_source') == 'foods_cleaned.json':
            by_generic_name[name_key].append(record)
        brand_key = (_norm(record.get('marka') or ''), name_key)
        if record.get('_source') == 'foods_brands_tr.json':
            by_brand_name[brand_key].append(record)

    issues.extend(_duplicate_issues(by_source_id, 'duplicate_source_id', 'critical'))
    issues.extend(_duplicate_issues(by_barcode, 'duplicate_barcode', 'critical'))
    issues.extend(_duplicate_issues(by_generic_name, 'duplicate_generic_name', 'warning'))
    issues.extend(_duplicate_issues(by_brand_name, 'duplicate_brand_name', 'warning'))
    return issues


def _duplicate_issues(groups, code, severity):
    issues = []
    for key, rows in groups.items():
        if not key or len(rows) <= 1:
            continue
        ids = ', '.join(r['kaynak_id'] for r in rows[:5])
        for record in rows:
            issues.append(_issue(severity, code, record, f'{len(rows)} records share key={key}; ids={ids}'))
    return issues


def _build_report(records, issues, *, raw_count, source):
    issue_counts = Counter(i.code for i in issues)
    severity_counts = Counter(i.severity for i in issues)
    return {
        'source': source,
        'raw_count': raw_count,
        'record_count': len(records),
        'issue_counts': issue_counts,
        'severity_counts': dict(severity_counts),
        'top_issue_codes': [
            {'code': code, 'count': count}
            for code, count in issue_counts.most_common()
        ],
        'issues': [i.as_dict() for i in sorted(
            issues,
            key=lambda i: (-SEVERITY_ORDER[i.severity], i.code, i.isim, i.kaynak_id),
        )],
    }


def _issue(severity, code, record, detail):
    return FoodQualityIssue(
        severity,
        code,
        record.get('kaynak_id') or '',
        record.get('isim') or '',
        detail,
        record.get('_source') or '',
    )


def _nullable_decimal(value):
    return None if value is None else Decimal(str(value))


def _decimal(value):
    if value in (None, ''):
        return Decimal('0')
    return Decimal(str(value))


def _looks_placeholder(name):
    n = _norm(name)
    return n in {'unknown', 'bilinmeyen', 'urun', 'product', 'food'} or n.startswith('test ')


def sugar_hint(record):
    return _decimal(record.get('seker_100g'))


def _is_polyol_likely(record, *, carbs, sugar, calories):
    text = _search_text(record)
    polyol_terms = (
        'sakız', 'sakiz', 'gum', 'mentos', 'vivident', 'first', 'x-fresh',
        'x fresh', 'sugarfree', 'sugar free', 'şekersiz', 'sekersiz',
    )
    if any(term in text for term in polyol_terms):
        return carbs >= Decimal('40') and sugar <= Decimal('5') and calories < carbs * Decimal('4')

    fat = _decimal(record.get('yag_100g'))
    protein = _decimal(record.get('protein_100g'))
    return (
        carbs >= Decimal('40')
        and sugar <= Decimal('1')
        and fat <= Decimal('1')
        and protein <= Decimal('1')
        and calories < carbs * Decimal('3.2')
    )


def _is_sodium_concentrated_product(record):
    text = _search_text(record)
    sodium_terms = (
        'bulyon', 'bouillon', 'stock cube', 'tuz', 'salt',
    )
    return any(term in text for term in sodium_terms)


def _is_unlisted_fiber_likely(record, *, calories, macro_energy):
    if calories <= macro_energy:
        return False
    text = _search_text(record)
    fiber_terms = (
        'tarcin', 'cinnamon', 'kahve', 'coffee', 'baharat', 'spice', 'kakao', 'cocoa',
    )
    return any(term in text for term in fiber_terms)


def _search_text(record):
    text = f"{record.get('isim') or ''} {record.get('isim_ingilizce') or ''} {record.get('marka') or ''}".casefold()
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
    return ''.join(ch for ch in normalized if not unicodedata.combining(ch))


def _norm(value):
    return (value or '').strip().casefold()
