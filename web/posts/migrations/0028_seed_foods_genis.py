"""Jenerik besin veritabanini genisletir (mobil foods_cleaned.json -> Besin).

Web beslenme takibi arama yapabilsin diye mobildeki 656 jenerik (dogrulanmis)
besini Besin tablosuna aktarir. Idempotent: get_or_create(isim=...) ile mevcut
9 seed (0019) ve tekrarli calistirmalarda cakismaz.

Mikrobesinler (sodyum/lif/seker vb.) Besin modelinde olmadigi icin atlanir;
sadece 4 makro + isim + is_verified alinir.
"""
import json
import os
from decimal import Decimal, ROUND_HALF_UP

from django.db import migrations

# protein/karb/yag: max_digits=5, decimal_places=1 -> en fazla 9999.9
_MAX_MAKRO = Decimal('9999.9')


def _dec1(value):
    """JSON sayisini 1 ondalikli Decimal'e cevirir (float hassasiyet kaybi yok)."""
    try:
        d = Decimal(str(value if value is not None else 0)).quantize(
            Decimal('0.1'), rounding=ROUND_HALF_UP
        )
    except Exception:
        return Decimal('0.0')
    if d < 0:
        return Decimal('0.0')
    return d if d <= _MAX_MAKRO else _MAX_MAKRO


def _kalori(value):
    try:
        k = int(round(float(value or 0)))
    except (TypeError, ValueError):
        return 0
    return max(0, min(k, 2147483647))


def seed_foods(apps, schema_editor):
    Besin = apps.get_model('posts', 'Besin')
    json_path = os.path.join(os.path.dirname(__file__), '..', 'data', 'foods_cleaned.json')
    json_path = os.path.abspath(json_path)
    if not os.path.exists(json_path):
        # Veri dosyasi yoksa sessizce gec (migration yine de ilerlesin).
        return

    with open(json_path, encoding='utf-8') as fh:
        foods = json.load(fh)

    for food in foods:
        isim = (food.get('isim') or '').strip()
        if not isim:
            continue
        Besin.objects.get_or_create(
            isim=isim,
            defaults={
                'kalori_100g': _kalori(food.get('kalori100g')),
                'protein_100g': _dec1(food.get('protein100g')),
                'karbonhidrat_100g': _dec1(food.get('karbonhidrat100g')),
                'yag_100g': _dec1(food.get('yag100g')),
                'is_verified': bool(food.get('isVerified', False)),
            },
        )


class Migration(migrations.Migration):

    dependencies = [
        ('posts', '0027_seed_builtin_rozetler'),
    ]

    operations = [
        migrations.RunPython(seed_foods, migrations.RunPython.noop),
    ]
