"""Audit canonical food records for V1 data-quality cleanup.

Examples:
    python manage.py audit_besinler
    python manage.py audit_besinler --source db
    python manage.py audit_besinler --format json --limit 5
"""
import os

from django.core.management.base import BaseCommand, CommandError

from posts.besin_quality import (
    audit_db_foods,
    audit_json_foods,
    has_blocking_issues,
    render_report_text,
    report_to_json,
)
from posts.models import Besin


class Command(BaseCommand):
    help = "Besin dataset kalite denetimi: duplicate, makro/mikro mantik ve import sorunlari."

    def add_arguments(self, parser):
        parser.add_argument(
            '--source',
            choices=('json', 'db'),
            default='json',
            help="Denetlenecek kaynak: posts/data JSON dosyalari veya posts_besin DB tablosu.",
        )
        parser.add_argument(
            '--data-dir',
            default=None,
            help="JSON dosyalarinin klasoru (varsayilan: posts/data).",
        )
        parser.add_argument(
            '--format',
            choices=('text', 'json'),
            default='text',
            help="Rapor formati.",
        )
        parser.add_argument(
            '--limit',
            type=int,
            default=10,
            help="Text raporda her sorun kodu icin gosterilecek ornek sayisi.",
        )
        parser.add_argument(
            '--fail-level',
            choices=('none', 'warning', 'error', 'critical'),
            default='none',
            help="Bu seviye ve ustu sorun varsa komutu basarisiz bitir.",
        )

    def handle(self, *args, **options):
        if options['source'] == 'json':
            data_dir = options['data_dir'] or os.path.join(
                os.path.dirname(__file__), '..', '..', 'data',
            )
            data_dir = os.path.abspath(data_dir)
            if not os.path.isdir(data_dir):
                raise CommandError(f"Klasor bulunamadi: {data_dir}")
            report = audit_json_foods(data_dir)
        else:
            report = audit_db_foods(Besin.objects.all().iterator(chunk_size=1000))

        if options['format'] == 'json':
            self.stdout.write(report_to_json(report))
        else:
            self.stdout.write(render_report_text(report, limit=max(1, options['limit'])))

        if has_blocking_issues(report, options['fail_level']):
            raise CommandError(
                f"Besin audit fail-level={options['fail_level']} icin sorun buldu."
            )
