"""posts/data/foods_*.json -> posts_besin tam import (jenerik backfill + markali).

0028 yalniz 656 jenerik besini (4 makro, isim ile) eklemisti. Bu migration:
  - o 656 jenerik satira kaynak_id + isim_ingilizce + mikrobesin backfill'i yapar,
  - foods_brands_tr.json'daki ~3249 markali urunu ekler.

Mantik posts/besin_import.py icinde (management command ile ortak, tek kaynak).
Idempotent: tekrar calissa bile (degismeyen satira dokunmaz) guvenli; geri alma
no-op (veriyi silmeyiz).
"""
import os

from django.db import migrations


def import_besinler(apps, schema_editor):
    Besin = apps.get_model('posts', 'Besin')
    from posts.besin_import import import_foods

    data_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'data'))
    import_foods(Besin, data_dir)


class Migration(migrations.Migration):

    dependencies = [
        ('posts', '0029_besin_mikrobesin_kaynak'),
    ]

    operations = [
        migrations.RunPython(import_besinler, migrations.RunPython.noop),
    ]
