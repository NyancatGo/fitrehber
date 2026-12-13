from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from decimal import Decimal

from posts.models import Besin, Icerik, Kategori, OgunKaydi, Profil


class SeedDemoKomutuTesti(TestCase):
    @override_settings(DEBUG=True)
    def test_demo_verisi_olusur_ve_tekrar_calisinca_cogalmaz(self):
        call_command('seed_demo', password='demo-test-sifre', stdout=StringIO())
        call_command('seed_demo', password='demo-test-sifre', stdout=StringIO())

        self.assertTrue(User.objects.get(username='demo_admin').is_superuser)
        self.assertFalse(User.objects.get(username='demo_uye').is_superuser)
        self.assertTrue(User.objects.get(username='demo_uye').check_password('demo-test-sifre'))
        self.assertEqual(Kategori.objects.filter(isim='Antrenman').count(), 1)
        self.assertEqual(Icerik.objects.filter(baslik__startswith='Sabah mı').count(), 1)

    @override_settings(DEBUG=True)
    def test_ornek_profil_ve_ogunler_tekrar_calisinca_cogalmaz(self):
        Besin.objects.create(
            isim='Demo Yulaf', kalori_100g=380,
            protein_100g=Decimal('13.0'), karbonhidrat_100g=Decimal('67.0'), yag_100g=Decimal('7.0'),
        )
        call_command('seed_demo', password='demo-test-sifre', stdout=StringIO())
        call_command('seed_demo', password='demo-test-sifre', stdout=StringIO())

        uye = User.objects.get(username='demo_uye')
        profil = Profil.objects.get(user=uye)
        self.assertEqual(profil.kilo, Decimal('82'))
        self.assertTrue(profil.is_onboarded)
        self.client.force_login(uye)
        self.assertEqual(self.client.get('/beslenme/').status_code, 200)
        sabah = OgunKaydi.objects.filter(user=uye, ogun_tipi='sabah', besin_isim__icontains='Yulaf')
        self.assertTrue(sabah.exists())
        self.assertEqual(sabah.count(), 1)
        kayit = sabah.first()
        self.assertEqual(kayit.kalori, round(kayit.besin.kalori_100g * 60 / 100))

    @override_settings(DEBUG=False)
    def test_debug_kapaliyken_reddeder(self):
        with self.assertRaises(CommandError):
            call_command('seed_demo', stdout=StringIO())
