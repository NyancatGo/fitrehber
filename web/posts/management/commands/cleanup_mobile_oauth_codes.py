from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from posts.models import MobileOAuthCode


class Command(BaseCommand):
    help = 'Süresi dolmuş mobil OAuth yetkilendirme kodlarını (varsayılan: 5 dakikadan eski) veritabanından temizler.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--minutes',
            type=int,
            default=5,
            help='Kaç dakikadan eski kodların silineceği (varsayılan: 5)',
        )

    def handle(self, *args, **options):
        minutes = options['minutes']
        cutoff = timezone.now() - timedelta(minutes=minutes)
        deleted_count, _ = MobileOAuthCode.objects.filter(created_at__lt=cutoff).delete()
        self.stdout.write(
            self.style.SUCCESS(
                f'{deleted_count} adet süresi dolmuş mobil OAuth kodu başarıyla temizlendi (eşik: {minutes} dakika).'
            )
        )

