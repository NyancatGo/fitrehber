"""Promote safe staged source records into canonical Besin rows."""
from django.core.management.base import BaseCommand, CommandError

from posts.besin_sources import promote_source_records


class Command(BaseCommand):
    help = "Kalite skoru yeterli staged kaynak kayitlarini canonical Besin tablosuna aktarir."

    def add_arguments(self, parser):
        parser.add_argument('--min-score', type=int, default=90)
        parser.add_argument('--limit', type=int, default=None)
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        min_score = options['min_score']
        if min_score < 0 or min_score > 100:
            raise CommandError('--min-score 0-100 arasinda olmali.')
        stats = promote_source_records(
            min_score=min_score,
            limit=options['limit'],
            dry_run=options['dry_run'],
        )
        mode = 'dry-run' if options['dry_run'] else 'persist'
        self.stdout.write(self.style.SUCCESS(
            f"Besin source promote {mode}: toplam {stats['toplam']}, "
            f"aktarilan {stats['aktarilan']}, baglanan {stats['baglanan']}, "
            f"atlanan {stats['atlanan']}"
        ))
