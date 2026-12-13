from django.db import migrations

def delete_legacy_eggs(apps, schema_editor):
    Besin = apps.get_model('posts', 'Besin')
    OgunKaydi = apps.get_model('posts', 'OgunKaydi')
    
    # Base foods
    yumurta = Besin.objects.filter(isim='yumurta').first()
    yumurta_aki = Besin.objects.filter(isim='yumurta akı').first() or Besin.objects.filter(isim='yumurta beyazı').first()
    
    # 1. Migrate OgunKaydi referencing 'büyük boy yumurta' or 'küçük boy yumurta' to 'yumurta'
    buyuk_yumurta = Besin.objects.filter(isim='büyük boy yumurta').first()
    kucuk_yumurta = Besin.objects.filter(isim='küçük boy yumurta').first()
    
    if yumurta:
        if buyuk_yumurta:
            OgunKaydi.objects.filter(besin=buyuk_yumurta).update(besin=yumurta, besin_isim=yumurta.isim)
        if kucuk_yumurta:
            OgunKaydi.objects.filter(besin=kucuk_yumurta).update(besin=yumurta, besin_isim=yumurta.isim)
            
    # 2. Migrate OgunKaydi referencing 'büyük boy yumurta akı' to 'yumurta akı'
    buyuk_yumurta_aki = Besin.objects.filter(isim='büyük boy yumurta akı').first()
    if yumurta_aki and buyuk_yumurta_aki:
        OgunKaydi.objects.filter(besin=buyuk_yumurta_aki).update(besin=yumurta_aki, besin_isim=yumurta_aki.isim)
        
    # 3. Delete the duplicate foods
    to_delete = Besin.objects.filter(isim__in=['büyük boy yumurta', 'büyük boy yumurta akı', 'küçük boy yumurta'])
    to_delete.delete()

class Migration(migrations.Migration):

    dependencies = [
        ('posts', '0032_update_portions_super_flexible'),
    ]

    operations = [
        migrations.RunPython(delete_legacy_eggs, migrations.RunPython.noop),
    ]
