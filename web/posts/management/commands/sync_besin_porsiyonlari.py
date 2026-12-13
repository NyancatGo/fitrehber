"""Besin porsiyonlarini mevcut kural setine gore idempotent yeniler.

Kullanim:
    python manage.py sync_besin_porsiyonlari
    python manage.py sync_besin_porsiyonlari --limit 100

Bu komut eski/elle eklenmis porsiyonlari silmez; yalniz beklenen porsiyonlari
ekler veya gram/sira/varsayilan alanlarini gunceller. Degisen besinlerde
updated_at dokunuldugu icin mobil delta sync yeni porsiyon bilgisini alir.
"""

from django.core.management.base import BaseCommand, CommandError

from posts.besin_import import seed_portions_for_food
from posts.models import Besin, BesinPorsiyon


class Command(BaseCommand):
    help = "posts_besinporsiyon kayitlarini mevcut porsiyon kural setiyle yeniler."

    def add_arguments(self, parser):
        parser.add_argument(
            '--limit',
            type=int,
            default=None,
            help="Yalniz ilk N besini isle (kontrollu canli deneme icin).",
        )

    def handle(self, *args, **options):
        qs = Besin.objects.order_by('id')
        limit = options.get('limit')
        if limit is not None and limit <= 0:
            raise CommandError("--limit pozitif bir tam sayi olmali.")
        if limit is not None:
            qs = qs[:limit]

        toplam = degisen = degismeyen = 0
        for besin in qs.iterator(chunk_size=500):
            toplam += 1
            if seed_portions_for_food(besin, BesinPorsiyon):
                degisen += 1
            else:
                degismeyen += 1

        self.stdout.write(self.style.SUCCESS(
            f"Tamamlandi -> toplam {toplam}, degisen {degisen}, degismeyen {degismeyen}"
        ))
