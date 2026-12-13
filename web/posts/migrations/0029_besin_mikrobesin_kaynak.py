"""Besin tablosuna mikrobesin + kaynak_id + isim_ingilizce + updated_at ekler.

WEB'i mobil/sunucu icin TEK BESIN KAYNAGI yapma adiminin sema kismi:
  - kaynak_id: mobil JSON id / OpenFoodFacts barkodu -> capraz-sistem eslestirme
    anahtari (senkronda mobil yerel kaydi sunucu kaydina baglar).
  - mikrobesinler (sodyum/potasyum/kolesterol/lif/seker/doymus_yag): mobil yerel
    veri kadar zengin olsun diye.
  - isim_ingilizce: mobil arama TR+EN isimde eslestirir.
  - updated_at: mobil ?since= delta senkronu icin.

Veriyi 0030 (data migration) doldurur.
"""
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('posts', '0028_seed_foods_genis'),
    ]

    operations = [
        migrations.AddField(
            model_name='besin',
            name='isim_ingilizce',
            field=models.CharField(blank=True, default='', max_length=120, verbose_name='İngilizce Ad'),
        ),
        migrations.AddField(
            model_name='besin',
            name='kaynak_id',
            field=models.CharField(blank=True, db_index=True, max_length=64, null=True, unique=True, verbose_name='Kaynak ID'),
        ),
        migrations.AddField(
            model_name='besin',
            name='sodyum_100g',
            field=models.DecimalField(blank=True, decimal_places=1, max_digits=7, null=True, verbose_name='Sodyum (mg/100g)'),
        ),
        migrations.AddField(
            model_name='besin',
            name='potasyum_100g',
            field=models.DecimalField(blank=True, decimal_places=1, max_digits=7, null=True, verbose_name='Potasyum (mg/100g)'),
        ),
        migrations.AddField(
            model_name='besin',
            name='kolesterol_100g',
            field=models.DecimalField(blank=True, decimal_places=1, max_digits=7, null=True, verbose_name='Kolesterol (mg/100g)'),
        ),
        migrations.AddField(
            model_name='besin',
            name='lif_100g',
            field=models.DecimalField(blank=True, decimal_places=1, max_digits=7, null=True, verbose_name='Lif (g/100g)'),
        ),
        migrations.AddField(
            model_name='besin',
            name='seker_100g',
            field=models.DecimalField(blank=True, decimal_places=1, max_digits=7, null=True, verbose_name='Şeker (g/100g)'),
        ),
        migrations.AddField(
            model_name='besin',
            name='doymus_yag_100g',
            field=models.DecimalField(blank=True, decimal_places=1, max_digits=7, null=True, verbose_name='Doymuş Yağ (g/100g)'),
        ),
        migrations.AddField(
            model_name='besin',
            name='updated_at',
            field=models.DateTimeField(auto_now=True, db_index=True, default=django.utils.timezone.now, verbose_name='Güncellenme'),
            preserve_default=False,
        ),
    ]
