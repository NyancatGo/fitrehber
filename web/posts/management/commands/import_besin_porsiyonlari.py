"""JSON veri dosyalarindaki `_porsiyonlar` alanini posts_besinporsiyon'a aktarir.

Kullanim:
    python manage.py import_besin_porsiyonlari --dry-run
    python manage.py import_besin_porsiyonlari

Neden ayri bir komut?
    `import_besinler` yalniz besinin kendi makro/mikro alanlarini okur; porsiyon
    bilgisini gormez. Ev yemegi veri setinde ("1 Kase 250 g", "1 Porsiyon 200 g")
    porsiyon kritik — kullanicinin pismis yemegi gram cinsinden tahmin etmesi cok
    zor. Bu komut o bosluğu kapatir.

`sync_besin_porsiyonlari` ile farki:
    O komut besin ADINDAN kural/sablon cikararak porsiyon uretir (paket boyutu
    regex'i vb.). Bu komut ise veri dosyasinda ACIKCA verilmis porsiyonlari
    aktarir. Ikisi birlikte calisabilir; ayni (besin, isim) ciftine denk gelirse
    son calisan gram/sira/varsayilan degerini gunceller.

Idempotent: mevcut porsiyonu silmez, yalnizca ekler veya alanlarini gunceller.
Degisiklik olan besinde `updated_at` tetiklenir (BesinPorsiyon.save icinde),
boylece mobil delta sync yeni porsiyonlari alir.
"""

import json
import os
from decimal import Decimal, InvalidOperation

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from posts.besin_import import DATA_FILES
from posts.besin_quality import normalize_food_text
from posts.models import Besin, BesinPorsiyon

# BesinPorsiyon.gram_esdegeri -> max_digits=6, decimal_places=1
_MAX_GRAM = Decimal('99999.9')
# BesinPorsiyon.isim -> max_length=50
_MAX_ISIM = 50


class Command(BaseCommand):
    help = "Veri dosyalarindaki _porsiyonlar alanini posts_besinporsiyon'a aktarir."

    def add_arguments(self, parser):
        parser.add_argument(
            '--data-dir',
            default='posts/data',
            help="JSON dosyalarinin klasoru (varsayilan: posts/data).",
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help="DB'ye yazmadan kac porsiyon eklenecegini/guncellenecegini raporla.",
        )

    def handle(self, *args, **options):
        data_dir = options['data_dir']
        dry_run = options['dry_run']

        if not os.path.isdir(data_dir):
            raise CommandError(f"Klasor bulunamadi: {data_dir}")

        istenen = self._porsiyonlari_oku(data_dir)
        if not istenen:
            self.stdout.write(self.style.WARNING(
                "Hicbir dosyada _porsiyonlar alani bulunamadi; yapilacak is yok."
            ))
            return

        # kaynak_id -> Besin eslesmesi (tek sorgu)
        besinler = {
            b.kaynak_id: b
            for b in Besin.objects.filter(kaynak_id__in=list(istenen)).only('id', 'kaynak_id')
        }

        eslesmeyen = [k for k in istenen if k not in besinler]
        stats = {'besin': 0, 'yeni': 0, 'guncellenen': 0, 'degismeyen': 0, 'atlanan': 0}

        with transaction.atomic():
            for kaynak_id, porsiyonlar in istenen.items():
                besin = besinler.get(kaynak_id)
                if besin is None:
                    continue
                stats['besin'] += 1
                self._besini_isle(besin, porsiyonlar, stats, dry_run)
            if dry_run:
                transaction.set_rollback(True)

        mod = 'dry-run' if dry_run else 'persist'
        self.stdout.write(self.style.SUCCESS(
            f"Porsiyon import {mod}: besin {stats['besin']}, "
            f"yeni {stats['yeni']}, guncellenen {stats['guncellenen']}, "
            f"degismeyen {stats['degismeyen']}, atlanan {stats['atlanan']}"
        ))
        if eslesmeyen:
            self.stdout.write(self.style.WARNING(
                f"DB'de karsiligi olmayan kaynak_id: {len(eslesmeyen)} "
                f"(ornek: {eslesmeyen[:3]}) — once import_besinler calistirin."
            ))

    # --- yardimcilar -------------------------------------------------------

    def _porsiyonlari_oku(self, data_dir):
        """kaynak_id -> [(isim, gram, varsayilan, sira), ...] haritasi dondurur."""
        harita = {}
        for fname in DATA_FILES:
            path = os.path.join(data_dir, fname)
            if not os.path.exists(path):
                continue
            with open(path, encoding='utf-8') as fh:
                try:
                    rows = json.load(fh)
                except ValueError:
                    self.stdout.write(self.style.WARNING(f"{fname}: bozuk JSON, atlandi."))
                    continue
            for raw in rows:
                if not isinstance(raw, dict):
                    continue
                ham = raw.get('_porsiyonlar')
                if not isinstance(ham, list) or not ham:
                    continue
                kaynak_id = str(raw.get('id') or '').strip()
                if not kaynak_id:
                    continue
                temiz = self._porsiyon_listesini_temizle(ham)
                if temiz:
                    harita[kaynak_id] = temiz
        return harita

    def _porsiyon_listesini_temizle(self, ham):
        temiz = []
        for index, item in enumerate(ham):
            if not isinstance(item, dict):
                continue
            isim = str(item.get('isim') or '').strip()[:_MAX_ISIM]
            if not isim:
                continue
            gram = self._gram(item.get('gram'))
            if gram is None:
                continue
            # Sira 10'ar artar; ileride elle araya ekleme yapmak kolay olsun.
            temiz.append((isim, gram, bool(item.get('varsayilan')), (index + 1) * 10))
        # Varsayilan olan en sona alinir: BesinPorsiyon.save() varsayilan=True
        # kaydedildiginde ayni besindeki digerlerini False yapiyor, bu yuzden
        # varsayilanin EN SON yazilmasi gerekiyor ki o kazansin.
        temiz.sort(key=lambda p: p[2])
        return temiz

    @staticmethod
    def _gram(value):
        if value is None:
            return None
        try:
            gram = Decimal(str(value).replace(',', '.'))
        except (InvalidOperation, ValueError):
            return None
        if gram <= 0 or gram > _MAX_GRAM:
            return None
        return gram.quantize(Decimal('0.1'))

    def _besini_isle(self, besin, porsiyonlar, stats, dry_run):
        # Eslesme NORMALIZE isimle yapilir. Aksi halde `sync_besin_porsiyonlari`
        # kural setinin urettigi "Yemek kaşığı" ile veri dosyasindaki
        # "Yemek Kaşığı" ayri kayit sayilir ve kullanici ayni porsiyonu listede
        # iki kez gorur (unique_together buyuk/kucuk harfe duyarli).
        # Eslesirse mevcut kaydin ismi korunur, yalniz sayisal alanlar guncellenir.
        mevcut = {}
        for p in besin.porsiyonlar.all():
            mevcut.setdefault(normalize_food_text(p.isim), p)
        for isim, gram, varsayilan, sira in porsiyonlar:
            obj = mevcut.get(normalize_food_text(isim))
            if obj is None:
                stats['yeni'] += 1
                if not dry_run:
                    BesinPorsiyon.objects.create(
                        besin=besin, isim=isim, gram_esdegeri=gram,
                        varsayilan=varsayilan, sira=sira,
                    )
                continue
            degisti = (
                obj.gram_esdegeri != gram
                or obj.varsayilan != varsayilan
                or obj.sira != sira
            )
            if not degisti:
                stats['degismeyen'] += 1
                continue
            stats['guncellenen'] += 1
            if not dry_run:
                obj.gram_esdegeri = gram
                obj.varsayilan = varsayilan
                obj.sira = sira
                obj.save(update_fields=['gram_esdegeri', 'varsayilan', 'sira'])
