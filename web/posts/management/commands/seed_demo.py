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
import io
import secrets
from datetime import date
from pathlib import Path
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from posts.models import Besin, Icerik, Kategori, OgunKaydi, Profil, Yorum


KATEGORILER = ['Antrenman', 'Beslenme', 'Supplement', 'Sağlıklı Yaşam']

# Kapak gorseli renkleri (ust, alt) - kategoriye gore
KAPAK_RENKLERI = {
    'Antrenman': ((30, 41, 59), (220, 38, 38)),
    'Beslenme': ((20, 83, 45), (34, 197, 94)),
    'Supplement': ((49, 46, 129), (139, 92, 246)),
    'Sağlıklı Yaşam': ((12, 74, 110), (14, 165, 233)),
}

YAZILAR = [
    (
        'haber',
        'Antrenman',
        'Yeni başlayanlar için tam vücut antrenmanı',
        '<p>Haftada üç gün, her seferinde tüm ana kas gruplarını çalıştıran basit bir program: '
        'squat, şınav, kürek çekiş ve plank. Her harekette 3 set, 8-12 tekrar yeterli.</p>'
    ),
    (
        'haber',
        'Beslenme',
        'Günlük protein ihtiyacı nasıl hesaplanır?',
        '<p>Düzenli antrenman yapan biri için kilogram başına 1,6-2,2 g protein sık önerilen bir aralıktır. '
        '75 kg biri için bu, günde yaklaşık 120-165 g demektir.</p>'
    ),
    (
        'haber',
        'Sağlıklı Yaşam',
        'Uyku, toparlanmanın en ucuz takviyesi',
        '<p>Kas gelişimi antrenmanda değil, dinlenirken olur. Gece 7-9 saat uyku, '
        'hem performansı hem iştah dengesini destekler.</p>'
    ),
    (
        'haber',
        'Supplement',
        'Kreatin hakkında bilmen gereken 5 şey',
        '<p>Kreatin monohidrat, en çok araştırılmış sporcu takviyelerinden biridir. '
        'Günde 3-5 g, yükleme yapmadan da etkilidir.</p>'
    ),
    (
        'soru',
        'Sağlıklı Yaşam',
        'Sabah mı akşam mı spor yapmak daha iyi?',
        '<p>İş programım değişken, hangisi daha sürdürülebilir olur?</p>',
    ),
    (
        'soru',
        'Beslenme',
        'Mercimek çorbası diyet için uygun mu?',
        '<p>Akşamları bir kase mercimek çorbası içiyorum, kalori açığımı bozar mı?</p>',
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
            if tur == 'haber' and not icerik.resim:
                kapak = _kapak_gorseli(kategori)
                if kapak:
                    icerik.resim.save(f'demo-{icerik.pk}.png', ContentFile(kapak), save=True)
            if created and tur == 'soru':
                Yorum.objects.create(
                    icerik=icerik,
                    yazar=admin,
                    mesaj='Düzenli yapabildiğin saat en iyisidir. (demo yorum)',
                )

        self._ornek_beslenme(uye)

        self.stdout.write(self.style.SUCCESS('Demo verisi hazir.'))
        self.stdout.write('Kullanicilar: demo_admin (yonetici), demo_uye (uye)')
        self.stdout.write('E-posta ile giris: demo_admin@example.com / demo_uye@example.com')
        if not options['password']:
            self.stdout.write(f'Sifre (bir kez gosterilir): {password}')

    def _ornek_beslenme(self, user):
        """demo_uye'ye ornek profil ve bugune ait birkac ogun kaydi ekler."""
        # Profil'i taze oku: User kaydedilirken sinyalle olusan onbellekteki
        # nesne is_onboarded=False tasiyabilir ve tam kayitta onu geri yazar.
        profil = Profil.objects.get(user=user)
        if profil.kilo is None:
            profil.cinsiyet = 'E'
            profil.boy = Decimal('178')
            profil.kilo = Decimal('82')
            profil.hedef_kilo = Decimal('76')
            profil.fitness_hedefi = 'Yağ kaybı'
            profil.dogum_tarihi = date(1998, 5, 1)
        profil.is_onboarded = True
        profil.save()
        if not user.first_name:
            user.first_name, user.last_name = 'Demo', 'Üye'
            user.save(update_fields=['first_name', 'last_name'])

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


def _kapak_gorseli(kategori):
    """Demo yazilari icin logolu, renkli bir kapak (PNG bayt) uretir."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:  # Pillow yoksa kapaksiz devam et
        return None

    genislik, yukseklik = 1200, 630
    ust, alt = KAPAK_RENKLERI.get(kategori, ((30, 41, 59), (245, 158, 11)))
    gorsel = Image.new('RGB', (genislik, yukseklik))
    ciz = ImageDraw.Draw(gorsel)
    for y in range(yukseklik):
        t = y / (yukseklik - 1)
        renk = tuple(round(ust[i] + (alt[i] - ust[i]) * t) for i in range(3))
        ciz.line([(0, y), (genislik, y)], fill=renk)

    logo_yolu = Path(__file__).resolve().parents[2] / 'static' / 'images' / 'logo.png'
    if logo_yolu.exists():
        logo = Image.open(logo_yolu).convert('RGBA')
        kutu = logo.getbbox()
        if kutu:
            logo = logo.crop(kutu)
        logo.thumbnail((720, 360))
        konum = ((genislik - logo.width) // 2, (yukseklik - logo.height) // 2)
        gorsel.paste(logo, konum, logo)

    tampon = io.BytesIO()
    gorsel.save(tampon, format='PNG', optimize=True)
    return tampon.getvalue()
