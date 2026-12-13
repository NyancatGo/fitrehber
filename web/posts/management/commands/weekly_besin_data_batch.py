"""Run the weekly food-data maintenance batch.

This command intentionally wraps the existing food-data commands instead of
adding a new data model. It keeps the weekly cPanel operation repeatable:
quality first, user-search needs second, controlled OFF promotion last.
"""
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Haftalik besin veri kalite, arama ihtiyaci ve kontrollu promote akisini calistirir."

    def add_arguments(self, parser):
        parser.add_argument('--audit-limit', type=int, default=20)
        parser.add_argument('--min-count', type=int, default=3)
        parser.add_argument('--min-score', type=int, default=90)
        parser.add_argument('--promote-limit', type=int, default=100)
        parser.add_argument(
            '--input',
            dest='input_path',
            default='posts/data/foods_brands_tr.json',
            help='OpenFoodFacts kaynak dosyasi. Haftalik batch bunu yalniz dry-run okur.',
        )
        parser.add_argument(
            '--skip-promote',
            action='store_true',
            help='Persist promote adimini atla; yalniz dry-run raporu uret.',
        )
        parser.add_argument(
            '--restart-passenger',
            action='store_true',
            help='Batch sonunda passenger_wsgi.py dosyasina touch at.',
        )

    def handle(self, *args, **options):
        audit_limit = _positive_int(options['audit_limit'], '--audit-limit')
        min_count = _positive_int(options['min_count'], '--min-count')
        min_score = options['min_score']
        promote_limit = _positive_int(options['promote_limit'], '--promote-limit')

        if min_score < 0 or min_score > 100:
            raise CommandError('--min-score 0-100 arasinda olmali.')

        steps = [
            ('Django check', 'check', {}),
            (
                'DB food audit',
                'audit_besinler',
                {'source': 'db', 'fail_level': 'error', 'limit': audit_limit},
            ),
            (
                'Persist quality score, flags and aliases',
                'refresh_besin_quality',
                {'source': 'db', 'persist': True},
            ),
            (
                'Aggregate weak or empty searches',
                'aggregate_arama_ihtiyaclari',
                {'min_count': min_count},
            ),
            (
                'USDA ingest dry-run',
                'ingest_usda',
                {'query': 'apple', 'dry_run': True, 'skip_if_unconfigured': True, 'data_types': ['Foundation', 'SR Legacy']},
            ),
            (
                'OpenFoodFacts ingest dry-run',
                'ingest_openfoodfacts',
                {'input_path': options['input_path'], 'dry_run': True},
            ),
            (
                'Promote dry-run',
                'promote_besin_kaynaklari',
                {'dry_run': True, 'min_score': min_score, 'limit': promote_limit},
            ),
        ]

        if not options['skip_promote']:
            steps.append((
                'Promote safe staged foods',
                'promote_besin_kaynaklari',
                {'dry_run': False, 'min_score': min_score, 'limit': promote_limit},
            ))

        steps.extend([
            ('Sync portions', 'sync_besin_porsiyonlari', {}),
            ('Final Django check', 'check', {}),
        ])

        total = len(steps)
        for index, (label, command_name, kwargs) in enumerate(steps, start=1):
            self.stdout.write(self.style.MIGRATE_HEADING(f'[{index}/{total}] {label}'))
            call_command(command_name, stdout=self.stdout, stderr=self.stderr, **kwargs)

        if options['restart_passenger']:
            Path('passenger_wsgi.py').touch(exist_ok=True)
            self.stdout.write(self.style.SUCCESS('Passenger restart touch tamamlandi.'))

        self.stdout.write(self.style.SUCCESS('Haftalik besin veri batch tamamlandi.'))


def _positive_int(value, option_name):
    if value is None or value <= 0:
        raise CommandError(f'{option_name} pozitif bir tam sayi olmali.')
    return value
