"""posts/data/foods_*.json dosyalarini posts_besin tablosuna idempotent import eder.

Kullanim:
    python manage.py import_besinler
    python manage.py import_besinler --data-dir /baska/yol
    python manage.py import_besinler --dry-run

Besin dataset'i guncellendiginde (yeni foods_*.json) elle calistirilir; mobil
bir sonraki senkronda yalniz degisenleri ceker. 0030 migration ilk deploy'da
ayni mantigi otomatik calistirir.
"""
import os

from django.core.management.base import BaseCommand

from posts.besin_import import import_foods
from posts.models import Besin


class Command(BaseCommand):
    help = "foods_*.json -> posts_besin idempotent import/yenileme."

    def add_arguments(self, parser):
        parser.add_argument(
            '--data-dir',
            default=None,
            help="JSON dosyalarinin klasoru (varsayilan: posts/data).",
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help="DB'ye yazmadan kac yeni/guncellenecek kayit oldugunu raporla.",
        )

    def handle(self, *args, **options):
        data_dir = options['data_dir'] or os.path.join(
            os.path.dirname(__file__), '..', '..', 'data',
        )
        data_dir = os.path.abspath(data_dir)
        if not os.path.isdir(data_dir):
            self.stderr.write(self.style.ERROR(f"Klasor bulunamadi: {data_dir}"))
            return

        stats = import_foods(
            Besin,
            data_dir,
            log=lambda m: self.stdout.write(m),
            dry_run=options['dry_run'],
        )
        durum = "Dry-run tamamlandi" if options['dry_run'] else "Tamamlandi"
        self.stdout.write(self.style.SUCCESS(
            f"{durum} -> toplam {stats['toplam']}, yeni {stats['yeni']}, "
            f"guncellenen {stats['guncellenen']}, degismeyen {stats['degismeyen']}"
        ))
