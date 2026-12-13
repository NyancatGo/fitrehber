"""Persist quality score/status and review flags for canonical foods."""
from django.core.management.base import BaseCommand

from posts.besin_import import sync_aliases_for_food
from posts.besin_quality import quality_result_for_record, record_from_besin
from posts.models import (
    KALITE_BAYRAGI_AKTIF,
    KALITE_BAYRAGI_COZULDU,
    KALITE_BAYRAGI_YOK_SAY,
    KAYNAK_TIPI_OPENFOODFACTS,
    KAYNAK_TIPI_SEED,
    Besin,
    BesinAlias,
    BesinKaliteBayragi,
)


class Command(BaseCommand):
    help = "Besin kalite skoru/durumu ve inceleme bayraklarini hesaplar."

    def add_arguments(self, parser):
        parser.add_argument('--source', choices=('db',), default='db')
        parser.add_argument('--persist', action='store_true', help="Sonuclari DB'ye yazar.")
        parser.add_argument('--limit', type=int, default=None)

    def handle(self, *args, **options):
        qs = Besin.objects.order_by('id')
        if options['limit']:
            qs = qs[:options['limit']]

        stats = {
            'toplam': 0,
            'guncellenen': 0,
            'bayrak_yeni': 0,
            'bayrak_guncellenen': 0,
            'bayrak_cozulen': 0,
            'alias_degisen': 0,
        }
        for besin in qs.iterator(chunk_size=500):
            stats['toplam'] += 1
            record = record_from_besin(besin)
            result = quality_result_for_record(record)

            if options['persist']:
                changed_fields = []
                for field, value in (
                    ('quality_score', result['score']),
                    ('quality_status', result['status']),
                    ('source_type', _infer_source_type(besin)),
                ):
                    if getattr(besin, field) != value:
                        setattr(besin, field, value)
                        changed_fields.append(field)
                if changed_fields:
                    besin.save(update_fields=changed_fields + ['updated_at'])
                    stats['guncellenen'] += 1
                flag_stats = _persist_flags(besin, result['issues'])
                for key, value in flag_stats.items():
                    stats[key] += value
                if sync_aliases_for_food(besin, BesinAlias):
                    stats['alias_degisen'] += 1
            elif result['score'] < 100 or result['issues']:
                stats['guncellenen'] += 1

        mode = 'persist' if options['persist'] else 'dry-run'
        self.stdout.write(self.style.SUCCESS(
            f"Besin quality {mode}: toplam {stats['toplam']}, "
            f"guncellenen {stats['guncellenen']}, "
            f"bayrak_yeni {stats['bayrak_yeni']}, "
            f"bayrak_guncellenen {stats['bayrak_guncellenen']}, "
            f"bayrak_cozulen {stats['bayrak_cozulen']}, "
            f"alias_degisen {stats['alias_degisen']}"
        ))


def _persist_flags(besin, issues):
    stats = {'bayrak_yeni': 0, 'bayrak_guncellenen': 0, 'bayrak_cozulen': 0}
    seen = set()
    for issue in issues:
        detail = issue['detail'][:255]
        key = (issue['code'], detail)
        seen.add(key)
        obj, created = BesinKaliteBayragi.objects.get_or_create(
            besin=besin,
            code=issue['code'],
            detail=detail,
            defaults={
                'severity': issue['severity'],
                'source': issue.get('source') or '',
                'status': KALITE_BAYRAGI_AKTIF,
            },
        )
        if created:
            stats['bayrak_yeni'] += 1
            continue
        if obj.status == KALITE_BAYRAGI_YOK_SAY:
            continue
        changed = False
        if obj.status != KALITE_BAYRAGI_AKTIF:
            obj.status = KALITE_BAYRAGI_AKTIF
            changed = True
        if obj.severity != issue['severity']:
            obj.severity = issue['severity']
            changed = True
        if obj.source != (issue.get('source') or ''):
            obj.source = issue.get('source') or ''
            changed = True
        if changed:
            obj.save(update_fields=['status', 'severity', 'source', 'updated_at'])
            stats['bayrak_guncellenen'] += 1

    active = BesinKaliteBayragi.objects.filter(besin=besin, status=KALITE_BAYRAGI_AKTIF)
    for obj in active:
        if (obj.code, obj.detail) not in seen:
            obj.status = KALITE_BAYRAGI_COZULDU
            obj.save(update_fields=['status', 'updated_at'])
            stats['bayrak_cozulen'] += 1
    return stats


def _infer_source_type(besin):
    if besin.source_type and besin.source_type != 'manual':
        return besin.source_type
    if besin.barkod and str(besin.barkod).isdigit():
        return KAYNAK_TIPI_OPENFOODFACTS
    if besin.kaynak_id:
        return KAYNAK_TIPI_SEED
    return besin.source_type or 'manual'
