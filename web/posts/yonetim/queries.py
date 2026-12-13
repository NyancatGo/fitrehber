from django.contrib.auth.models import User
from django.db.models import Count, Max, Q
from django.utils import timezone

from core.models import BannedIP
from posts.models import (
    AdminActionLog,
    Aktivite,
    Besin,
    GuvenlikIhlali,
    GunlukAktivite,
    Icerik,
    Kategori,
    Profil,
    Rozet,
    YAYIN_DURUMU_YAYINDA,
    Yorum,
)


def dashboard_metrics():
    now = timezone.now()
    return {
        'toplam_kullanici': User.objects.filter(is_superuser=False).count(),
        'bugun_aktif': GunlukAktivite.objects.filter(tarih=now.date()).values('user').distinct().count(),
        'banli_sayisi': Profil.objects.filter(is_banned=True).count(),
        'susturulmus_sayisi': Profil.objects.filter(timeout_until__gt=now).count(),
        'icerik_sayisi': Icerik.objects.count(),
        'inceleme_icerik': Icerik.objects.exclude(durum=YAYIN_DURUMU_YAYINDA).count(),
        'yorum_sayisi': Yorum.objects.count(),
        'inceleme_yorum': Yorum.objects.exclude(durum=YAYIN_DURUMU_YAYINDA).count(),
        'guvenlik_ihlali': GuvenlikIhlali.objects.count(),
        'ip_ban': BannedIP.objects.count(),
        'besin_sayisi': Besin.objects.count(),
        'onayli_besin': Besin.objects.filter(is_verified=True).count(),
    }


def recent_context():
    return {
        'son_aksiyonlar': AdminActionLog.objects.select_related('actor')[:12],
        'son_ihlaller': GuvenlikIhlali.objects.select_related('user')[:8],
        'son_aktiviteler': Aktivite.objects.select_related('user', 'icerik', 'yorum')[:10],
    }


def user_queryset(*, query='', status='hepsi'):
    now = timezone.now()
    qs = User.objects.filter(is_superuser=False).select_related('profil').annotate(
        icerik_sayisi=Count('icerik', distinct=True),
        yorum_sayisi=Count('yazdigi_yorumlar', distinct=True),
        son_aktivite=Max('aktiviteler__tarih'),
    )
    if query:
        qs = qs.filter(Q(username__icontains=query) | Q(email__icontains=query))
    if status == 'banli':
        qs = qs.filter(profil__is_banned=True)
    elif status == 'susturulmus':
        qs = qs.filter(profil__timeout_until__gt=now)
    elif status == 'pasif':
        qs = qs.filter(is_active=False)
    elif status == 'normal':
        qs = qs.filter(is_active=True, profil__is_banned=False).exclude(profil__timeout_until__gt=now)
    return qs.order_by('-date_joined')


def content_queryset(*, query='', durum='', tur='', kategori=''):
    qs = Icerik.objects.select_related('yazar__profil', 'kategori', 'durum_guncelleyen')
    if query:
        qs = qs.filter(Q(baslik__icontains=query) | Q(yazi__icontains=query) | Q(yazar__username__icontains=query))
    if durum:
        qs = qs.filter(durum=durum)
    if tur:
        qs = qs.filter(tur=tur)
    if kategori:
        qs = qs.filter(kategori_id=kategori)
    return qs.order_by('-tarih')


def comment_queryset(*, query='', durum=''):
    qs = Yorum.objects.select_related('yazar__profil', 'icerik', 'durum_guncelleyen')
    if query:
        qs = qs.filter(Q(mesaj__icontains=query) | Q(yazar__username__icontains=query) | Q(icerik__baslik__icontains=query))
    if durum:
        qs = qs.filter(durum=durum)
    return qs.order_by('-tarih')


def taxonomy_context():
    return {
        'kategoriler': Kategori.objects.annotate(icerik_sayisi=Count('icerik')).order_by('isim'),
        'rozetler': Rozet.objects.order_by('sira', 'id'),
    }


def food_queryset(*, query='', verified=''):
    qs = Besin.objects.all()
    if query:
        qs = qs.filter(Q(isim__icontains=query) | Q(marka__icontains=query) | Q(barkod__icontains=query))
    if verified == '1':
        qs = qs.filter(is_verified=True)
    elif verified == '0':
        qs = qs.filter(is_verified=False)
    return qs.order_by('isim', 'marka')
