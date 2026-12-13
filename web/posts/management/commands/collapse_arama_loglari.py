"""Gecmis BesinAramaLog kayitlarindaki tus-vurusu gurultusunu geriye donuk toplar.

Kullanim:
    python manage.py collapse_arama_loglari --dry-run
    python manage.py collapse_arama_loglari
    python manage.py collapse_arama_loglari --pencere 30

Neden gerekli?
    Canli arama her tus vurusunda `besin_ara` istegi atiyordu ve her istek ayri
    bir log satiri uretiyordu ("ba", "bah", "bahs", "bahs p" -> 4 satir).
    `beslenme_views._log_besin_arama` artik bunu yazma aninda tek kayda topluyor,
    ancak DUZELTME ONCESI birikmis kayitlar hala kirli. Prod olcumunde benzersiz
    sorgularin %59'u baska bir sorgunun onekiydi.

    `aggregate_arama_ihtiyaclari` bu tablonun uzerinde calisiyor; temizlenmeden
    "kullanici neyi bulamiyor" sinyali kullanilamaz.

Mantik (canli davranisla birebir ayni):
    Ayni kullanicinin ardisik iki kaydi ayni yazim dizisindense (biri digerinin
    oneki) ve pencere icindeyse, ONCEKI kayit silinir. Zincirin sonunda ayakta
    kalan kayit kullanicinin YERLESTIGI son sorguyu tasir — o kaydin query,
    result_count ve top_result alanlari zaten dogru oldugu icin hicbir alan
    degistirilmez, yalnizca gereksiz satirlar silinir.

Kullanicisi olmayan (user=None) kayitlar gruplanamadigi icin dokunulmaz.
"""

from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from posts.besin_quality import normalize_food_text
from posts.models import BesinAramaLog


class Command(BaseCommand):
    help = "Gecmis arama loglarindaki yazim dizilerini tek kayda toplar."

    def add_arguments(self, parser):
        parser.add_argument(
            '--pencere',
            type=int,
            default=15,
            help="Ayni diziye sayilacak azami saniye farki (varsayilan: 15).",
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help="Silmeden kac kayit birlesecegini raporla.",
        )

    def handle(self, *args, **options):
        saniye = options['pencere']
        if saniye <= 0:
            raise CommandError("--pencere pozitif olmali.")
        pencere = timedelta(seconds=saniye)
        dry_run = options['dry_run']

        toplam = BesinAramaLog.objects.count()
        silinecek = []
        zincir_sayisi = 0

        gruplar = (
            BesinAramaLog.objects
            .exclude(user__isnull=True)
            .values_list('user_id', 'source')
            .distinct()
        )

        for user_id, source in gruplar:
            kayitlar = list(
                BesinAramaLog.objects
                .filter(user_id=user_id, source=source)
                .order_by('created_at', 'id')
                .only('id', 'query', 'created_at')
            )
            onceki = None
            zincirde = False
            for kayit in kayitlar:
                if (
                    onceki is not None
                    and kayit.created_at - onceki.created_at <= pencere
                    and self._ayni_dizi(onceki.query, kayit.query)
                ):
                    # onceki, bu kaydin ara adimi -> gereksiz
                    silinecek.append(onceki.id)
                    if not zincirde:
                        zincir_sayisi += 1
                        zincirde = True
                else:
                    zincirde = False
                onceki = kayit

        kalan = toplam - len(silinecek)
        if not dry_run and silinecek:
            with transaction.atomic():
                # Buyuk listelerde tek IN sorgusu sisirmesin diye parcali sil.
                for i in range(0, len(silinecek), 500):
                    BesinAramaLog.objects.filter(id__in=silinecek[i:i + 500]).delete()

        mod = 'dry-run' if dry_run else 'persist'
        self.stdout.write(self.style.SUCCESS(
            f"Arama logu toplama {mod}: toplam {toplam}, "
            f"silinen {len(silinecek)}, kalan {kalan}, "
            f"birlestirilen zincir {zincir_sayisi}"
        ))
        if toplam:
            oran = 100.0 * len(silinecek) / toplam
            self.stdout.write(f"Gurultu orani: %{oran:.0f}")

    @staticmethod
    def _ayni_dizi(onceki, yeni):
        a = normalize_food_text(onceki)
        b = normalize_food_text(yeni)
        if not a or not b:
            return False
        return a.startswith(b) or b.startswith(a)
