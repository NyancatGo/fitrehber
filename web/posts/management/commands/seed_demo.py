"""Yerel gelistirme icin sahte (gercek kisiye ait olmayan) demo verisi.

Kullanim:
    python manage.py seed_demo
    python manage.py seed_demo --password "kendi-sifren"

Olusturulanlar:
    - demo_admin (superuser) ve demo_uye (normal uye) kullanicilari
    - Birkac kategori, blog yazisi, forum sorusu ve yorum
    - demo_uye icin ornek profil (boy, kilo, hedef) ve bugunun ogunleri

Sifre verilmezse rastgele uretilir ve yalnizca konsola bir kez yazilir.
Komut tekrar calistirilabilir; var olan kayitlari cogaltmaz.
Production veritabaninda calistirilmamasi icin DEBUG=False iken --force ister.
"""
import secrets
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from posts.models import Besin, Icerik, Kategori, OgunKaydi, Profil, Yorum


KATEGORILER = ['Antrenman', 'Beslenme', 'Supplement', 'Saglikli Yasam']

YAZILAR = [
    (
        'haber',
        'Antrenman',
        'Yeni baslayanlar icin tam vucut antrenmani',
        '<p>Haftada uc gun, her seferinde tum ana kas gruplarini calistiran '
        'basit bir program. Bu metin demo icin yazilmistir.</p>',
    ),
    (
        'haber',
        'Beslenme',
        'Gunluk protein ihtiyaci nasil hesaplanir?',
        '<p>Kilogram basina protein hedefi, aktivite duzeyine gore degisir. '
        'Bu metin demo icin yazilmistir.</p>',
    ),
    (
        'soru',
        'Saglikli Yasam',
        'Sabah mi aksam mi spor yapmak daha iyi?',
        '<p>Is programim degisken, hangisi daha surdurulebilir olur?</p>',
    ),
]


class Command(BaseCommand):
    help = 'Yerel gelistirme icin sahte demo kullanicilari ve icerikleri olusturur.'

    def add_arguments(self, parser):
        parser.add_argument('--password', help='Demo hesaplarin sifresi (verilmezse rastgele).')
        parser.add_argument(
            '--force',
            action='store_true',
            help='DEBUG=False iken de calistir (production veritabaninda KULLANMAYIN).',
        )

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG and not options['force']:
            raise CommandError('DEBUG=False. Demo verisi yalnizca yerel ortam icindir (--force ile zorlanabilir).')

        password = options['password'] or secrets.token_urlsafe(12)

        admin = self._kullanici('demo_admin', 'demo_admin@example.com', password, superuser=True)
        uye = self._kullanici('demo_uye', 'demo_uye@example.com', password, superuser=False)

        kategoriler = {isim: Kategori.objects.get_or_create(isim=isim)[0] for isim in KATEGORILER}

        for tur, kategori, baslik, yazi in YAZILAR:
            yazar = admin if tur == 'haber' else uye
            icerik, created = Icerik.objects.get_or_create(
                baslik=baslik,
                defaults={'yazi': yazi, 'yazar': yazar, 'kategori': kategoriler[kategori], 'tur': tur},
            )
            if created and tur == 'soru':
                Yorum.objects.create(
                    icerik=icerik,
                    yazar=admin,
                    mesaj='Duzenli yapabildigin saat en iyisidir. (demo yorum)',
                )

        self._ornek_beslenme(uye)

        self.stdout.write(self.style.SUCCESS('Demo verisi hazir.'))
        self.stdout.write('Kullanicilar: demo_admin (yonetici), demo_uye (uye)')
        self.stdout.write('E-posta ile giris: demo_admin@example.com / demo_uye@example.com')
        if not options['password']:
            self.stdout.write(f'Sifre (bir kez gosterilir): {password}')

    def _ornek_beslenme(self, user):
        """demo_uye'ye ornek profil ve bugune ait birkac ogun kaydi ekler."""
        profil = user.profil
        if profil.kilo is None:
            profil.cinsiyet = 'E'
            profil.boy = Decimal('178')
            profil.kilo = Decimal('82')
            profil.hedef_kilo = Decimal('76')
            profil.fitness_hedefi = 'Kilo vermek ve kas korumak'
            profil.save()

        bugun = timezone.localdate()
        if OgunKaydi.objects.filter(user=user, tarih=bugun).exists():
            return

        # (ogun, besin adinda gecen kelime, gram)
        ornekler = [
            ('sabah', 'Yulaf', 60),
            ('sabah', 'Yumurta', 100),
            ('ogle', 'Mercimek', 250),
            ('aksam', 'Tavuk', 180),
            ('atistirmalik', 'Muz', 120),
        ]
        for ogun, arama, gram in ornekler:
            besin = Besin.objects.filter(isim__icontains=arama).order_by('-quality_score', 'id').first()
            if besin is None:
                continue
            oran = Decimal(gram) / Decimal(100)
            OgunKaydi.objects.create(
                user=user,
                tarih=bugun,
                ogun_tipi=ogun,
                besin=besin,
                besin_isim=besin.isim,
                miktar=Decimal(gram),
                miktar_birimi='g',
                kalori=round(besin.kalori_100g * oran),
                protein=(besin.protein_100g * oran).quantize(Decimal('0.1')),
                karbonhidrat=(besin.karbonhidrat_100g * oran).quantize(Decimal('0.1')),
                yag=(besin.yag_100g * oran).quantize(Decimal('0.1')),
            )

    def _kullanici(self, username, email, password, *, superuser):
        user, created = User.objects.get_or_create(username=username, defaults={'email': email})
        if created:
            user.is_staff = superuser
            user.is_superuser = superuser
        user.email = email
        user.set_password(password)
        user.save()

        profil, _ = Profil.objects.get_or_create(user=user)
        if not profil.is_onboarded:
            profil.is_onboarded = True
            profil.save(update_fields=['is_onboarded'])

        # allauth e-posta dogrulamasi zorunlu; demo hesaplar dogrulanmis sayilir.
        try:
            from allauth.account.models import EmailAddress

            EmailAddress.objects.update_or_create(
                user=user,
                email=email,
                defaults={'verified': True, 'primary': True},
            )
        except Exception:  # allauth yoksa veya tablo henuz yoksa sessizce gec
            pass
        return user
