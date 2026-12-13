from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('posts', '0038_alter_kategori_options_alter_guvenlikihlali_tarih_and_more'),
    ]

    operations = [
        migrations.AddIndex(
            model_name='icerik',
            index=models.Index(fields=['durum', 'tur', '-tarih'], name='posts_icerik_pub_idx'),
        ),
        migrations.AddIndex(
            model_name='yorum',
            index=models.Index(fields=['icerik', 'durum', 'parent'], name='posts_yorum_tree_idx'),
        ),
    ]
