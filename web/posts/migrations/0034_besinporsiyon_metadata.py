from django.db import migrations, models


def _choose_default(portions):
    if not portions:
        return None

    by_name = {p.isim: p for p in portions}
    for preferred in (
        'Porsiyon',
        'Adet (Standart)',
        'Adet (Orta - M)',
        'Adet (Orta Boy)',
        'Adet',
        'Kase',
    ):
        if preferred in by_name:
            return by_name[preferred]

    for p in portions:
        lowered = p.isim.casefold()
        if 'standart' in lowered or 'orta' in lowered:
            return p

    return portions[0]


def populate_portion_metadata(apps, schema_editor):
    from django.utils import timezone

    Besin = apps.get_model('posts', 'Besin')
    BesinPorsiyon = apps.get_model('posts', 'BesinPorsiyon')

    updates = []
    current_besin_id = None
    group = []

    def flush(items):
        if not items:
            return
        default = _choose_default(items)
        default_id = default.id if default else None
        for index, portion in enumerate(items):
            portion.sira = index * 10
            portion.varsayilan = portion.id == default_id
            updates.append(portion)

    for portion in BesinPorsiyon.objects.order_by('besin_id', 'id').iterator():
        if current_besin_id is None:
            current_besin_id = portion.besin_id
        if portion.besin_id != current_besin_id:
            flush(group)
            current_besin_id = portion.besin_id
            group = []
        group.append(portion)
    flush(group)

    if updates:
        BesinPorsiyon.objects.bulk_update(updates, ['sira', 'varsayilan'], batch_size=1000)

    # Force mobile delta sync to receive the new nested portion metadata.
    Besin.objects.all().update(updated_at=timezone.now())


class Migration(migrations.Migration):

    dependencies = [
        ('posts', '0033_delete_legacy_egg_sizes'),
    ]

    operations = [
        migrations.AddField(
            model_name='besinporsiyon',
            name='sira',
            field=models.PositiveSmallIntegerField(db_index=True, default=100, verbose_name='Sıra'),
        ),
        migrations.AddField(
            model_name='besinporsiyon',
            name='varsayilan',
            field=models.BooleanField(db_index=True, default=False, verbose_name='Varsayılan Porsiyon'),
        ),
        migrations.AlterModelOptions(
            name='besinporsiyon',
            options={
                'ordering': ['sira', 'id'],
                'verbose_name': 'Besin Porsiyonu',
                'verbose_name_plural': 'Besin Porsiyonları',
            },
        ),
        migrations.RunPython(populate_portion_metadata, migrations.RunPython.noop),
    ]
