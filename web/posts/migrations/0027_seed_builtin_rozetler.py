# Yerlesik 6 rozeti posts_rozet tablosuna seed eder.
# Boylece rozet esikleri tek kaynaktan (DB) yonetilir; WEB ve fitrehber-api
# ayni kayitlari okur. Mevcut key'lere dokunulmaz (idempotent).

from django.db import migrations

BUILTIN_ROZETLER = [
    {
        'key': 'ilk_adim', 'isim': 'İlk Adım', 'ikon': 'target',
        'aciklama': 'İlk sorunu sorarak topluluğa katıl.',
        'hedef_soru': 1, 'hedef_yorum': 0, 'hedef_begeni': 0, 'sira': 10,
    },
    {
        'key': 'aktif', 'isim': 'Aktif', 'ikon': 'star',
        'aciklama': 'Soru, yorum ve beğeni hedeflerini tamamla.',
        'hedef_soru': 10, 'hedef_yorum': 15, 'hedef_begeni': 20, 'sira': 20,
    },
    {
        'key': 'begenme', 'isim': 'Beğeni Tutkunu', 'ikon': 'heart',
        'aciklama': 'Topluluktaki yorum ve içerikleri beğenerek destek ol.',
        'hedef_soru': 0, 'hedef_yorum': 0, 'hedef_begeni': 200, 'sira': 30,
    },
    {
        'key': 'konuskan', 'isim': 'Konuşkan', 'ikon': 'chat',
        'aciklama': 'Yorum yaparak tartışmalara katıl.',
        'hedef_soru': 0, 'hedef_yorum': 150, 'hedef_begeni': 0, 'sira': 40,
    },
    {
        'key': 'populer', 'isim': 'Popüler', 'ikon': 'flame',
        'aciklama': 'Sorularınla topluluğa yön ver.',
        'hedef_soru': 100, 'hedef_yorum': 0, 'hedef_begeni': 0, 'sira': 50,
    },
    {
        'key': 'vip', 'isim': 'VIP', 'ikon': 'crown',
        'aciklama': 'Tüm ileri seviye topluluk hedeflerini tamamla.',
        'hedef_soru': 300, 'hedef_yorum': 450, 'hedef_begeni': 600, 'sira': 60,
    },
]


def seed_rozetler(apps, schema_editor):
    Rozet = apps.get_model('posts', 'Rozet')
    for veri in BUILTIN_ROZETLER:
        Rozet.objects.get_or_create(key=veri['key'], defaults={**veri, 'aktif': True})


def unseed_rozetler(apps, schema_editor):
    Rozet = apps.get_model('posts', 'Rozet')
    Rozet.objects.filter(key__in=[v['key'] for v in BUILTIN_ROZETLER]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('posts', '0026_yonetim_v2_moderation_audit'),
    ]

    operations = [
        migrations.RunPython(seed_rozetler, unseed_rozetler),
    ]
