"""Stage USDA FoodData Central records without publishing them directly."""

from django.core.management.base import BaseCommand, CommandError

from posts.besin_sources import (
    fetch_usda_search_results,
    ingest_usda_records,
    load_source_rows,
)


class Command(BaseCommand):
    help = "USDA FoodData Central kayitlarini BesinKaynakKaydi staging tablosuna alir."

    def add_arguments(self, parser):
        parser.add_argument(
            '--input',
            dest='input_path',
            default=None,
            help="USDA kaynak dosyasi (.json, .jsonl veya .jsonl.gz).",
        )
        parser.add_argument(
            '--query',
            default=None,
            help="FoodData Central API uzerinden aranacak kelime.",
        )
        parser.add_argument('--api-key', default=None)
        parser.add_argument(
            '--data-type',
            action='append',
            dest='data_types',
            default=None,
            help="USDA dataType filtresi. Birden cok kez verilebilir (Foundation, SR Legacy vb.).",
        )
        parser.add_argument('--limit', type=int, default=25)
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument(
            '--skip-if-unconfigured',
            action='store_true',
            help="API key/input yoksa hata yerine islemi atla.",
        )

    def handle(self, *args, **options):
        input_path = options['input_path']
        query = (options['query'] or '').strip()

        if input_path:
            try:
                rows = load_source_rows(input_path, limit=options['limit'])
            except (OSError, ValueError) as exc:
                raise CommandError(str(exc))
        elif query:
            try:
                rows = fetch_usda_search_results(
                    query,
                    api_key=options.get('api_key'),
                    data_types=options.get('data_types'),
                    page_size=options['limit'],
                )
            except ValueError as exc:
                if options['skip_if_unconfigured']:
                    self.stdout.write(self.style.WARNING(f"USDA ingest atlandi: {exc}"))
                    return
                raise CommandError(str(exc))
            except Exception as exc:
                raise CommandError(f"USDA API istegi basarisiz: {exc}")
        else:
            if options['skip_if_unconfigured']:
                self.stdout.write(self.style.WARNING("USDA ingest atlandi: --input veya --query verilmedi."))
                return
            raise CommandError("--input veya --query verilmelidir.")

        stats = ingest_usda_records(rows, dry_run=options['dry_run'])
        mode = 'dry-run' if options['dry_run'] else 'persist'
        self.stdout.write(self.style.SUCCESS(
            f"USDA ingest {mode}: toplam {stats['toplam']}, "
            f"gecersiz {stats['gecersiz']}, yeni {stats['yeni']}, "
            f"guncellenen {stats['guncellenen']}, degismeyen {stats['degismeyen']}"
        ))
