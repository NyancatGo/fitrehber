"""Stage OpenFoodFacts records without publishing them directly."""
from django.core.management.base import BaseCommand, CommandError

from posts.besin_sources import ingest_openfoodfacts_records, load_source_rows


class Command(BaseCommand):
    help = "OpenFoodFacts JSON/JSONL kayitlarini BesinKaynakKaydi staging tablosuna alir."

    def add_arguments(self, parser):
        parser.add_argument(
            '--input',
            dest='input_path',
            default='posts/data/foods_brands_tr.json',
            help="OpenFoodFacts kaynak dosyasi (.json, .jsonl veya .jsonl.gz).",
        )
        parser.add_argument('--limit', type=int, default=None)
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        try:
            rows = load_source_rows(options['input_path'], limit=options['limit'])
        except (OSError, ValueError) as exc:
            raise CommandError(str(exc))

        stats = ingest_openfoodfacts_records(rows, dry_run=options['dry_run'])
        mode = 'dry-run' if options['dry_run'] else 'persist'
        self.stdout.write(self.style.SUCCESS(
            f"OpenFoodFacts ingest {mode}: toplam {stats['toplam']}, "
            f"gecersiz {stats['gecersiz']}, yeni {stats['yeni']}, "
            f"guncellenen {stats['guncellenen']}, degismeyen {stats['degismeyen']}"
        ))
