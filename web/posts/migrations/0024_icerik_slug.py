from django.db import migrations, models
from django.utils.text import slugify

TURKCE_KARAKTER_MAP = str.maketrans('çğıöşüÇĞİÖŞÜ', 'cgiosuCGIOSU')


def _turkce_slugify(text):
    return slugify(str(text or '').translate(TURKCE_KARAKTER_MAP))[:200]


def slug_doldur(apps, schema_editor):
    Icerik = apps.get_model('posts', 'Icerik')
    kullanilan = set(
        Icerik.objects.exclude(slug__isnull=True).exclude(slug='').values_list('slug', flat=True)
    )
    for icerik in Icerik.objects.filter(slug__isnull=True).order_by('id'):
        base = _turkce_slugify(icerik.baslik) or 'icerik'
        slug = base
        counter = 2
        while slug in kullanilan:
            slug = f"{base}-{counter}"
            counter += 1
        kullanilan.add(slug)
        icerik.slug = slug
        icerik.save(update_fields=['slug'])


class Migration(migrations.Migration):

    dependencies = [
        ('posts', '0023_rozet'),
    ]

    operations = [
        migrations.AddField(
            model_name='icerik',
            name='slug',
            field=models.SlugField(blank=True, max_length=220, null=True, unique=True),
        ),
        migrations.RunPython(slug_doldur, migrations.RunPython.noop),
    ]
