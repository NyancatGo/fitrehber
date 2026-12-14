import unicodedata
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db import transaction
from django.db.models import Case, Count, IntegerField, Q, Sum, Value, When
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.contrib.auth.models import User
from rest_framework import generics, filters, status
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.throttling import ScopedRateThrottle
from .food_sources import barcode_lookup, stage_manual_contribution
from .models import (
    Aktivite, Kategori, Icerik, Yorum, Profil, YorumBegenenler,
    IcerikKaydedenler, IcerikBegenenler, GunlukBeslenmeSu, Besin, BesinAramaLog, OgunKaydi,
    BUILTIN_ROZET_KEYS, Rozet, YAYIN_DURUMU_YAYINDA, rozet_hedefleri, BesinPorsiyon,
)
from .pagination import OptionalPageNumberPagination
from .permissions import IsActiveUser, IsOnboardedUser
from .profile_utils import ensure_user_profile
from .throttling import WriteScopedThrottleMixin
from .serializers import (
    KategoriSerializer, IcerikListeSerializer,
    IcerikDetaySerializer, IcerikOlusturSerializer, YorumSerializer,
    YorumOzetSerializer, save_uploaded_media,
    ProfilSerializer, OnboardingSerializer, GunlukBeslenmeSuSerializer,
    BesinSerializer, BesinSyncSerializer, OgunKaydiSerializer,
)


def _normalize_food_text(value):
    """WEB'deki `posts.besin_quality.normalize_food_text` ile AYNI ciktiyi uretir.

    Bu iki fonksiyonun ayni kalmasi zorunlu: `posts_besinalias.normalized`
    sutununu WEB yaziyor, bu fonksiyon da o sutunda arama yapiyor. Bir harf
    ayrisirsa arama sessizce sonuc dondurmez.

    NFKD adimi kritik ve gozden kacmasi kolay: `'İ'.casefold()` Python'da
    'i' + U+0307 (birlesik nokta) uretir, yani asagidaki `.replace()` tablosuna
    hic takilmaz. Nokta yalniz burada temizlenir. Ayni adim Latin aksanlarini
    da (é, ñ, í) sade harfe indirger.

    Parite `api/tests.py::NormalizeParityTests` ile kilitlidir.
    """
    text = str(value or '').strip().casefold()
    text = (
        text
        .replace('ı', 'i')
        .replace('ğ', 'g')
        .replace('ü', 'u')
        .replace('ş', 's')
        .replace('ö', 'o')
        .replace('ç', 'c')
    )
    normalized = unicodedata.normalize('NFKD', text)
    stripped = ''.join(ch for ch in normalized if not unicodedata.combining(ch))
    return ' '.join(stripped.split())


_ARAMA_LOG_BIRLESTIRME_PENCERESI = timedelta(seconds=15)


def _ayni_yazim_dizisi(onceki, yeni):
    a = _normalize_food_text(onceki)
    b = _normalize_food_text(yeni)
    if not a or not b:
        return False
    return a.startswith(b) or b.startswith(a)


def _save_or_merge_search_log(
    *, user, query, normalized_query, result_count, source, top_result_id=None
):
    '''WEB `_log_besin_arama` ile ayni 15 sn'lik onek birlestirme penceresini uygular.'''
    now = timezone.now()
    if user is not None and getattr(user, 'is_authenticated', False):
        try:
            son = (
                BesinAramaLog.objects
                .filter(
                    user=user,
                    source=source,
                    created_at__gte=now - _ARAMA_LOG_BIRLESTIRME_PENCERESI,
                )
                .order_by('-created_at')
                .first()
            )
        except Exception:
            son = None
        if son is not None and _ayni_yazim_dizisi(son.query, query):
            son.query = query[:160]
            son.normalized_query = normalized_query[:180]
            son.result_count = min(result_count, 32767)
            if top_result_id is not None or source == 'api':
                son.top_result_id = top_result_id
            son.created_at = now
            son.save(update_fields=[
                'query', 'normalized_query', 'result_count',
                'top_result_id', 'created_at',
            ])
            return son

    create_kwargs = {
        'user': user,
        'query': query[:160],
        'normalized_query': normalized_query[:180],
        'result_count': min(result_count, 32767),
        'source': source,
        'created_at': now,
    }
    if top_result_id is not None or source == 'api':
        create_kwargs['top_result_id'] = top_result_id
    return BesinAramaLog.objects.create(**create_kwargs)


def _is_moderator(user):
    return bool(
        getattr(user, 'is_authenticated', False)
        and (getattr(user, 'is_staff', False) or getattr(user, 'is_superuser', False))
    )


def _ensure_not_timed_out(user, message):
    profile = getattr(user, 'profil', None)
    timeout_until = getattr(profile, 'timeout_until', None)
    if timeout_until and timeout_until > timezone.now():
        raise PermissionDenied(message)


def _parse_positive_int(value, field_name):
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise ValidationError({field_name: 'Must be an integer.'})
    if parsed < 1:
        raise ValidationError({field_name: 'Must be greater than zero.'})
    return parsed


def _parse_decimal(value, field_name, default=None):
    if value in (None, ''):
        if default is not None:
            parsed_default = Decimal(str(default))
            if parsed_default.is_finite():
                return parsed_default
            raise ValidationError({field_name: 'Must be a valid number.'})
        raise ValidationError({field_name: 'This field is required.'})
    try:
        parsed = Decimal(str(value).replace(',', '.'))
    except (InvalidOperation, ValueError):
        raise ValidationError({field_name: 'Must be a valid number.'})
    if not parsed.is_finite():
        raise ValidationError({field_name: 'Must be a valid number.'})
    return parsed


# Öğün kaydı sınırları (WEB beslenme_views.py ile parite):
#   - makro alanları DecimalField(5,1) -> en fazla 9999.9 (taşma engeli)
#   - miktar ham sayı tavanı: yalnız DecimalField(6,1) alanını taşırmamak için
#   - asıl kontrol _MAX_TOPLAM_GRAM: porsiyon çarpımından SONRA gerçek ağırlık
_MAX_MAKRO = Decimal('9999.9')
_MAX_MIKTAR = Decimal('10000')
_MAX_KALORI = 2147483647
_MAX_SU_ML = 100000

# Tek kayıtta izin verilen GERÇEK AĞIRLIK.
#
# Eskiden yalnız `miktar` (kaç tane) sınırlanıyordu; porsiyonun kaç gram ettiği
# hesaba katılmadığı için 1000 "Yemek Kaşığı" (15 kg, 59.700 kcal) sorunsuz
# kaydedilebiliyordu — bu kayıt üretim verisinde gerçekten var.
#
# 5 kg bilerek geniş: veritabanında 2.5 L'lik içecek paketleri var, 1 kg tavuk
# meşru bir giriş. Amaç insanı kısıtlamak değil, yazım hatasını yakalamak.
# Adet bazlı ayrı bir tavan KOYULMADI: adet sayısı tek başına bir şey ifade
# etmiyor (122 dilim pastırma = 610 g, tamamen normal), gram ifade ediyor.
#
# Parite `AramaParityTests` ile kilitlidir.
_MAX_TOPLAM_GRAM = Decimal('5000')


def _clamp_makro(value):
    """Son çare emniyet supabı — DB taşmasını engeller, tek başına yeterli DEĞİL.

    Gram tavanı devreye girdikten sonra veritabanı besinlerinde bu fonksiyon
    artık hiç tetiklenemez (5000 g × en yüksek makro 100 g/100g = 5000 g,
    tavan 9999.9). Kullanıcının makroyu elle yazdığı "özel besin" yolunda ise
    kırpma yerine AÇIK HATA verilir. Sessiz kırpma, kullanıcıya yanlış sayıyı
    doğru gibi gösteriyordu.
    """
    if value < 0:
        return Decimal('0.0')
    return value if value <= _MAX_MAKRO else _MAX_MAKRO


def _gram_hatasi(toplam_gram):
    """Tek kayıtta izin verilen ağırlık aşıldıysa kullanıcı mesajını döndürür.

    Kontrol `miktar` sayısına değil, porsiyon gramajıyla çarpıldıktan SONRA
    ortaya çıkan gerçek ağırlığa bakar. Sıra önemli: eski kod önce sayıyı
    doğruluyor, sonra çarpıyordu; çarpımın sonucunu kimse kontrol etmiyordu.

    Mesaj WEB beslenme_views._gram_hatasi ile aynı olmalı.
    """
    if toplam_gram > _MAX_TOPLAM_GRAM:
        return (
            'Tek kayıtta en fazla 5 kg girebilirsin. '
            'Daha fazla yediysen parça parça ekle.'
        )
    return None


def _makro_hatasi(protein, karbonhidrat, yag):
    """Elle girilen makroları doğrular; geçerliyse None döner.

    Yalnız "özel besin" yolunda kullanılır — orada değerleri kullanıcı yazar.
    Veritabanından gelen besinlerde makro hesaplanır, doğrulamaya gerek yoktur.
    """
    for ad, deger in (('Protein', protein), ('Karbonhidrat', karbonhidrat), ('Yağ', yag)):
        if deger < 0:
            return f'{ad} negatif olamaz.'
        if deger > _MAX_MAKRO:
            return f'{ad} en fazla {_MAX_MAKRO} g olabilir.'
    return None


# =============================================================================
# Aktivite + rozet (gamification) helper'lari
# =============================================================================
#
# WEB tarafinda models.py'da @receiver(post_save, sender=Icerik|Yorum) ve
# @receiver(m2m_changed, sender=...) sinyalleri Aktivite olusturup
# check_rozet_aktiviteleri'ni cagiriyor. API ayri bir Django process'i
# oldugu icin bu sinyaller burada tetiklenmez; mobil kullaniciya aktivite
# ve rozet uretilmez. Bu modulde explicit yapiyoruz.
#
# WEB'deki davranisla birebir uyumlu olmak icin:
#  - Begeni eklenirken Aktivite (tur='begeni') olustur, kaldirilirken sil.
#  - Kaydetme eklenirken Aktivite (tur='kayit') olustur, kaldirilirken sil.
#  - Yeni soru/yorum eklenirken Aktivite (tur='icerik'/'yorum') olustur.
#  - Rozet kontrolu: kullanicinin toplam soru/yorum/begeni sayisi
#    ROZET_HEDEFLERI esikleriyle karsilastirilir; her yeni esik gectiginde
#    Aktivite (tur='rozet') ekle. WEB'in mantigi.

# API mirror'da Aktivite.tarih = DateTimeField (auto_now_add YOK) — manuel
# timezone.now() set etmek zorundayiz, aksi halde DB NOT NULL hatasi verir.

# API'de begendigi_yorumlar reverse-relation yok (mirror modellerde M2M
# yerine ayri YorumBegenenler/IcerikBegenenler tablolari var). WEB'in
# check_rozet_aktiviteleri'sini bu yapiya gore yeniden yaziyoruz.
# Rozet esikleri artik tek kaynaktan okunur: models.rozet_hedefleri()
# (posts_rozet tablosu; bos ise models.ROZET_VARSAYILAN_HEDEFLER).
_ROZET_AKTIVITE_DETAY = {
    'ilk_adim': 'İlk Adım rozetini kazandın',
    'aktif': 'Aktif rozetini kazandın',
    'begenme': 'Beğenme rozetini kazandın',
    'populer': 'Popüler rozetini kazandın',
    'konuskan': 'Konuşkan rozetini kazandın',
    'vip': 'VIP rozetini kazandın',
}


def _aktivite_olustur(user, tur, *, icerik=None, yorum=None, detay=''):
    """Bir Aktivite kaydi olustur. WEB sinyalleriyle ayni satir yapisi."""
    return Aktivite.objects.create(
        user=user,
        tur=tur,
        icerik=icerik,
        yorum=yorum,
        detay=detay,
        tarih=timezone.now(),
    )


def _aktivite_sil(user, tur, *, icerik=None, yorum=None):
    """Belirli bir begeni/kayit Aktivite'sini kaldir (kullanici begeniyi geri
    aldiginda toggle pattern ile tutarli kalmasi icin).

    ONEMLI ayrim — ayni 'begeni' turunde iki Aktivite cesidi var:
      * icerik begeni : icerik=<makale>, yorum=NULL
      * yorum begeni  : icerik=<makalenin kendisi>, yorum=<yorum>
    Icerik begenisini silerken yalniz icerik filtrelersek, ayni makaledeki
    yorum-begeni Aktivite'leri de yanlislikla silinir. Bu yuzden:
      - yorum verildiyse  -> yorum FK'siyle hedefle (yeterince ayirt edici).
      - yorum verilmediyse -> yorum__isnull=True kosulu sart.

    Cogul kayit ihtimaline karsi filter().delete() kullaniyoruz."""
    qs = Aktivite.objects.filter(user=user, tur=tur)
    if yorum is not None:
        qs = qs.filter(yorum=yorum)
    elif icerik is not None:
        qs = qs.filter(yorum__isnull=True)
    if icerik is not None:
        qs = qs.filter(icerik=icerik)
    qs.delete()


def _rozet_kosul_sagliyor(hedef, toplam_soru, toplam_yorum, yapilan_begeni):
    """hedef dict'indeki tanimli TUM esikler karsilaniyorsa True doner.

    WEB'deki posts.models.rozet_kosul_sagliyor ile birebir ayni."""
    if not hedef:
        return False
    if hedef.get('soru') and toplam_soru < hedef['soru']:
        return False
    if hedef.get('yorum') and toplam_yorum < hedef['yorum']:
        return False
    if hedef.get('begeni') and yapilan_begeni < hedef['begeni']:
        return False
    return True


def _check_rozet_aktiviteleri(user):
    """Kullanicinin rozet hak ettigi yeni esikleri yakalar ve her yeni
    rozet icin tek bir Aktivite (tur='rozet') kaydi olusturur.

    Idempotent: ayni rozet icin ikinci kez Aktivite eklenmez (detay
    metnine gore filtre + exists kontrolu). WEB'deki check_rozet_aktiviteleri
    fonksiyonunun port'u. Esikler tek kaynaktan (posts_rozet) okunur."""
    # Yalniz yayinda olan icerik/yorumlar sayilir (WEB ile parite).
    toplam_soru = Icerik.objects.filter(
        yazar=user, tur='soru', durum=YAYIN_DURUMU_YAYINDA,
    ).count()
    toplam_yorum = Yorum.objects.filter(
        yazar=user, durum=YAYIN_DURUMU_YAYINDA,
    ).count()
    # WEB ve mobilde icerik begeni canli oldugu icin "begeni" rozeti
    # kullanicinin yaptigi tum begeni aksiyonlarini sayar.
    yapilan_begeni = (
        YorumBegenenler.objects.filter(
            user=user,
            yorum__durum=YAYIN_DURUMU_YAYINDA,
            yorum__icerik__durum=YAYIN_DURUMU_YAYINDA,
        ).count()
        + IcerikBegenenler.objects.filter(
            user=user, icerik__durum=YAYIN_DURUMU_YAYINDA,
        ).count()
    )

    h = rozet_hedefleri()
    kazanilan_detaylar = []
    for key in BUILTIN_ROZET_KEYS:
        if _rozet_kosul_sagliyor(h.get(key), toplam_soru, toplam_yorum, yapilan_begeni):
            kazanilan_detaylar.append(_ROZET_AKTIVITE_DETAY[key])

    # Admin panelinden eklenen ozel rozetler (WEB check_rozet_aktiviteleri
    # ile parite): tanimli tum hedefleri karsilanan ozel rozet icin de
    # Aktivite uretilir.
    try:
        for rozet in Rozet.objects.filter(aktif=True).exclude(key__in=BUILTIN_ROZET_KEYS):
            hedef = {}
            if rozet.hedef_soru > 0:
                hedef['soru'] = rozet.hedef_soru
            if rozet.hedef_yorum > 0:
                hedef['yorum'] = rozet.hedef_yorum
            if rozet.hedef_begeni > 0:
                hedef['begeni'] = rozet.hedef_begeni
            if _rozet_kosul_sagliyor(hedef, toplam_soru, toplam_yorum, yapilan_begeni):
                kazanilan_detaylar.append(f"{rozet.isim} rozetini kazandın")
    except Exception:
        pass

    for detay in kazanilan_detaylar:
        if not Aktivite.objects.filter(
            user=user, tur='rozet', detay=detay,
        ).exists():
            _aktivite_olustur(user, 'rozet', detay=detay)


def _gunluk_toplami_guncelle(user, tarih):
    """Kullanicinin belirli gune ait toplam kalori/makro agregasini yeniden hesaplar.

    Concurrency garantisi:
      1) GunlukBeslenmeSu satirini get_or_create ile garanti et.
      2) select_for_update() ile o satirin row-level lock'unu al — ayni gun
         icin baska bir ogun ekle/sil transaction'i ile carpismayi engeller.
      3) Lock altinda OgunKaydi tablosunu Sum() ile tara; bu sirada diger
         transaction kuyrukta bekler, dolayisiyla kendi INSERT'unu gormeyiz
         (REPEATABLE READ default) ama lock kuyrugu seri hale getirir.
      4) Sonucu ayni transaction icinde commit et.

    Cagiran fonksiyon (OgunEkle/OgunSil) bunu transaction.atomic() icinde
    cagirmali — aksi halde select_for_update bir hata firlatir."""
    # 1) Satiri olustur (idempotent).
    GunlukBeslenmeSu.objects.get_or_create(
        user=user,
        tarih=tarih,
        defaults={
            'su_ml': 0,
            'kalori_kcal': 0,
            'protein_g': Decimal('0.0'),
            'karbonhidrat_g': Decimal('0.0'),
            'yag_g': Decimal('0.0'),
        },
    )
    # 2) Lock al — race condition'i engelle.
    record = GunlukBeslenmeSu.objects.select_for_update().get(
        user=user, tarih=tarih,
    )
    # 3) Toplami lock altinda hesapla.
    toplamlar = OgunKaydi.objects.filter(user=user, tarih=tarih).aggregate(
        toplam_kalori=Sum('kalori'),
        toplam_protein=Sum('protein'),
        toplam_karbonhidrat=Sum('karbonhidrat'),
        toplam_yag=Sum('yag'),
    )
    record.kalori_kcal = toplamlar['toplam_kalori'] or 0
    record.protein_g = Decimal(str(toplamlar['toplam_protein'] or '0.0'))
    record.karbonhidrat_g = Decimal(str(toplamlar['toplam_karbonhidrat'] or '0.0'))
    record.yag_g = Decimal(str(toplamlar['toplam_yag'] or '0.0'))
    record.save(update_fields=['kalori_kcal', 'protein_g', 'karbonhidrat_g', 'yag_g'])
    return record


def _children_map(comment_rows):
    children = {}
    for row in comment_rows:
        children.setdefault(row.get('parent_id'), []).append(row['id'])
    return children


def _select_comment_thread_ids(comment_rows, root_ids, depth_limit=None):
    children = _children_map(comment_rows)
    available_ids = {row['id'] for row in comment_rows}
    selected = set()
    stack = [(root_id, 0) for root_id in root_ids if root_id in available_ids]

    while stack:
        comment_id, relative_depth = stack.pop()
        if comment_id in selected:
            continue
        selected.add(comment_id)
        if depth_limit is not None and relative_depth >= depth_limit:
            continue
        for child_id in reversed(children.get(comment_id, [])):
            stack.append((child_id, relative_depth + 1))

    return selected


def _build_comment_tree_meta(comment_rows, selected_ids=None):
    children = _children_map(comment_rows)
    comment_ids = {row['id'] for row in comment_rows}
    selected = set(selected_ids) if selected_ids is not None else None
    total_cache = {}

    def total_replies(comment_id):
        if comment_id in total_cache:
            return total_cache[comment_id]
        total = 0
        for child_id in children.get(comment_id, []):
            total += 1 + total_replies(child_id)
        total_cache[comment_id] = total
        return total

    has_more = set()
    if selected is not None:
        for comment_id in selected:
            if any(child_id not in selected for child_id in children.get(comment_id, [])):
                has_more.add(comment_id)

    return {
        'yanit_sayisi_by_id': {
            comment_id: len(children.get(comment_id, []))
            for comment_id in comment_ids
        },
        'toplam_yanit_sayisi_by_id': {
            comment_id: total_replies(comment_id)
            for comment_id in comment_ids
        },
        'has_more_reply_ids': has_more,
    }


class IcerikEngagementContextMixin:
    def get_serializer_context(self):
        context = super().get_serializer_context()
        user = getattr(self.request, 'user', None)
        liked_ids = set()
        saved_ids = set()

        if getattr(user, 'is_authenticated', False):
            liked_ids = set(
                IcerikBegenenler.objects.filter(user=user).values_list(
                    'icerik_id',
                    flat=True,
                )
            )
            saved_ids = set(
                IcerikKaydedenler.objects.filter(user=user).values_list(
                    'icerik_id',
                    flat=True,
                )
            )

        context['liked_icerik_ids'] = liked_ids
        context['saved_icerik_ids'] = saved_ids
        return context

class KategoriListesi(generics.ListAPIView):
    queryset = Kategori.objects.all()
    serializer_class = KategoriSerializer

class IcerikListesi(IcerikEngagementContextMixin, generics.ListCreateAPIView):
    serializer_class = IcerikListeSerializer
    filter_backends = [filters.SearchFilter]
    search_fields = ['baslik', 'yazi']
    pagination_class = OptionalPageNumberPagination
    parser_classes = [JSONParser, FormParser, MultiPartParser]

    def get_permissions(self):
        # ONEMLI: get_permissions sinif duzeyindeki permission_classes
        # listesini gormezden gelir; IsActiveUser'i burada da elle eklemezsek
        # banli/susturulmus kullanici GET/POST yapmaya devam eder
        # (guvenlik incelemesinde bulunan izin boslugu).
        if self.request.method == 'POST':
            return [IsAuthenticated(), IsActiveUser(), IsOnboardedUser()]
        return [IsActiveUser(), IsOnboardedUser()]

    def get_serializer_class(self):
        if self.request.method == 'POST':
            return IcerikOlusturSerializer
        return IcerikListeSerializer

    def get_queryset(self):
        # Yalniz yayinda olan icerikler listelenir; yorum sayaci da yalniz
        # yayinda olan yorumlari sayar (moderasyon paritesi).
        queryset = Icerik.objects.filter(durum=YAYIN_DURUMU_YAYINDA).annotate(
            yorum_sayisi=Count(
                'yorum',
                filter=Q(yorum__durum=YAYIN_DURUMU_YAYINDA),
                distinct=True,
            ),
            begeni_sayisi=Count('icerikbegenenler', distinct=True),
        ).order_by('-tarih')
        kategori_id = self.request.query_params.get('kategori')
        tur = self.request.query_params.get('tur')
        if kategori_id:
            queryset = queryset.filter(kategori_id=kategori_id)
        if tur:
            queryset = queryset.filter(tur=tur)
        return queryset

    def create(self, request, *args, **kwargs):
        _ensure_not_timed_out(
            request.user,
            'Geçici olarak susturulduğunuz için içerik paylaşamazsınız.',
        )

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        validated_data = dict(serializer.validated_data)
        upload = validated_data.pop('resim', None)
        if upload is not None:
            validated_data['resim'] = save_uploaded_media(upload, 'icerik_resimleri')

        instance = serializer.save(
            **validated_data,
            yazar=request.user,
            tur='soru',
            tarih=timezone.now(),
        )
        # WEB'de @receiver(post_save, sender=Icerik) yapiyor; API process'inde
        # bu sinyaller yuklenmez, dolayisiyla explicit cagiriyoruz.
        _aktivite_olustur(
            request.user, 'icerik', icerik=instance,
            detay='Yeni gönderi oluşturdun',
        )
        _check_rozet_aktiviteleri(request.user)

        response_serializer = IcerikDetaySerializer(
            instance,
            context=self.get_serializer_context(),
        )
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)

class IcerikDetay(IcerikEngagementContextMixin, generics.RetrieveDestroyAPIView):
    serializer_class = IcerikDetaySerializer
    permission_classes = [IsActiveUser, IsOnboardedUser]

    def get_queryset(self):
        # Gizlenen/arsivlenen icerik API'den 404 doner (moderasyon paritesi).
        return Icerik.objects.filter(durum=YAYIN_DURUMU_YAYINDA).annotate(
            yorum_sayisi=Count(
                'yorum',
                filter=Q(yorum__durum=YAYIN_DURUMU_YAYINDA),
                distinct=True,
            ),
            begeni_sayisi=Count('icerikbegenenler', distinct=True),
        )

    def destroy(self, request, *args, **kwargs):
        if not getattr(request.user, 'is_authenticated', False):
            return Response(
                {'detail': 'İçeriği silmek için giriş yapmalısınız.'},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        instance = self.get_object()
        if (
            not _is_moderator(request.user)
            and instance.yazar_id != getattr(request.user, 'id', None)
        ):
            return Response(
                {'detail': 'Bu içeriği silme yetkiniz yok.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().destroy(request, *args, **kwargs)

class YorumListesi(WriteScopedThrottleMixin, generics.ListCreateAPIView):
    serializer_class = YorumSerializer
    permission_classes = [IsActiveUser, IsOnboardedUser]
    # Throttle sadece POST'a uygulanir (WriteScopedThrottleMixin): yorum
    # listesi herkese aciktir, okuma tarafi kisitlanmamalidir.
    throttle_scope = 'yorum_yaz'

    def get_permissions(self):
        # Sinif duzeyi permission_classes get_permissions tarafindan ezilir —
        # IsActiveUser'i burada da elle eklemek zorundayiz.
        if self.request.method == 'POST':
            return [IsAuthenticated(), IsActiveUser(), IsOnboardedUser()]
        return [IsActiveUser(), IsOnboardedUser()]

    def get_queryset(self):
        icerik_id = self.kwargs['icerik_id']
        base_queryset = Yorum.objects.filter(
            icerik_id=icerik_id, durum=YAYIN_DURUMU_YAYINDA,
        )
        comment_rows = list(
            base_queryset.values('id', 'parent_id', 'depth', 'tarih')
        )
        selected_ids = None

        odak = self.request.query_params.get('odak')
        depth_limit_param = self.request.query_params.get('depth_limit')
        depth_limit = (
            _parse_positive_int(depth_limit_param, 'depth_limit')
            if depth_limit_param is not None
            else None
        )

        if odak is not None:
            focus_id = _parse_positive_int(odak, 'odak')
            if not any(row['id'] == focus_id for row in comment_rows):
                raise NotFound('Yorum bulunamadi.')
            if depth_limit is None:
                depth_limit = 2
            selected_ids = _select_comment_thread_ids(
                comment_rows,
                [focus_id],
                depth_limit,
            )
        elif depth_limit is not None:
            root_ids = [
                row['id']
                for row in comment_rows
                if row.get('parent_id') is None
            ]
            selected_ids = _select_comment_thread_ids(
                comment_rows,
                root_ids,
                depth_limit,
            )

        self._comment_tree_meta = _build_comment_tree_meta(
            comment_rows,
            selected_ids,
        )

        queryset = base_queryset.annotate(
            begeni_sayisi=Count('yorumbegenenler', distinct=True),
        ).order_by('tarih')

        if selected_ids is not None:
            queryset = queryset.filter(id__in=selected_ids)
        elif self.request.query_params.get('only_roots') == 'true':
            queryset = queryset.filter(parent__isnull=True)
        return queryset

    def get_serializer_context(self):
        context = super().get_serializer_context()
        user = getattr(self.request, 'user', None)
        liked_ids = set()
        if getattr(user, 'is_authenticated', False):
            liked_ids = set(
                YorumBegenenler.objects.filter(
                    user=user,
                    yorum__icerik_id=self.kwargs['icerik_id'],
                ).values_list('yorum_id', flat=True)
            )
        context['liked_yorum_ids'] = liked_ids
        context['icerik_id'] = self.kwargs['icerik_id']
        meta = getattr(self, '_comment_tree_meta', None)
        if meta is None:
            comment_rows = list(
                Yorum.objects.filter(
                    icerik_id=self.kwargs['icerik_id'],
                    durum=YAYIN_DURUMU_YAYINDA,
                ).values('id', 'parent_id', 'depth', 'tarih')
            )
            meta = _build_comment_tree_meta(comment_rows)
        context.update(meta)
        return context

    def perform_create(self, serializer):
        icerik = get_object_or_404(Icerik, id=self.kwargs['icerik_id'])
        _ensure_not_timed_out(
            self.request.user,
            'Geçici olarak susturulduğunuz için yorum yapamazsınız.',
        )
        parent = serializer.validated_data.get('parent')
        depth = parent.depth + 1 if parent is not None else 0
        yorum = serializer.save(
            yazar=self.request.user,
            icerik_id=self.kwargs['icerik_id'],
            tarih=timezone.now(),
            depth=depth,
        )
        # WEB @receiver(post_save, sender=Yorum) port'u — explicit Aktivite
        # + rozet kontrolu.
        _aktivite_olustur(
            self.request.user, 'yorum',
            icerik=icerik, yorum=yorum,
            detay='Yorum yaptın',
        )
        _check_rozet_aktiviteleri(self.request.user)


class YorumDetay(WriteScopedThrottleMixin, generics.DestroyAPIView):
    queryset = Yorum.objects.all()
    serializer_class = YorumSerializer
    permission_classes = [IsAuthenticated, IsActiveUser, IsOnboardedUser]
    throttle_scope = 'yorum_yaz'

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        if (
            not _is_moderator(request.user)
            and instance.yazar_id != getattr(request.user, 'id', None)
        ):
            return Response(
                {'detail': 'Bu yorumu silme yetkiniz yok.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().destroy(request, *args, **kwargs)

    def perform_destroy(self, instance):
        from .models import YorumBegenenler, Aktivite, Yorum
        def delete_recursively(yorum_obj):
            # Önce alt yorumları sil (recursive cascade)
            for child in Yorum.objects.filter(parent=yorum_obj):
                delete_recursively(child)
            
            # Yorumun bağlı olduğu beğenileri ve aktiviteleri sil
            YorumBegenenler.objects.filter(yorum=yorum_obj).delete()
            Aktivite.objects.filter(yorum=yorum_obj).delete()
            
            # En son yorumun kendisini sil
            yorum_obj.delete()
            
        delete_recursively(instance)


class YorumBegen(APIView):
    permission_classes = [IsAuthenticated, IsActiveUser, IsOnboardedUser]

    def post(self, request, yorum_id):
        yorum = get_object_or_404(Yorum, id=yorum_id)
        existing = YorumBegenenler.objects.filter(yorum=yorum, user=request.user)
        if existing.exists():
            existing.delete()
            begendim = False
            # Aktivite kaydini da kaldir (toggle pattern).
            _aktivite_sil(request.user, 'begeni', yorum=yorum)
        else:
            YorumBegenenler.objects.create(yorum=yorum, user=request.user)
            begendim = True
            # WEB m2m_changed sinyali port'u.
            _aktivite_olustur(
                request.user, 'begeni',
                icerik=yorum.icerik, yorum=yorum,
                detay='Bir yorumu beğendin',
            )
            _check_rozet_aktiviteleri(request.user)
        sayi = YorumBegenenler.objects.filter(yorum=yorum).count()
        return Response({'begendim': begendim, 'begeni_sayisi': sayi})


class IcerikBegen(APIView):
    permission_classes = [IsAuthenticated, IsActiveUser, IsOnboardedUser]

    def post(self, request, icerik_id):
        icerik = get_object_or_404(Icerik, id=icerik_id)
        existing = IcerikBegenenler.objects.filter(icerik=icerik, user=request.user)
        if existing.exists():
            existing.delete()
            begendim = False
            _aktivite_sil(request.user, 'begeni', icerik=icerik, yorum=None)
        else:
            IcerikBegenenler.objects.create(icerik=icerik, user=request.user)
            begendim = True
            _aktivite_olustur(
                request.user, 'begeni',
                icerik=icerik,
                detay='Icerigi begendin',
            )
            _check_rozet_aktiviteleri(request.user)
        sayi = IcerikBegenenler.objects.filter(icerik=icerik).count()
        return Response({'begendim': begendim, 'begeni_sayisi': sayi})


class IcerikKaydet(APIView):
    permission_classes = [IsAuthenticated, IsActiveUser, IsOnboardedUser]

    def post(self, request, icerik_id):
        icerik = get_object_or_404(Icerik, id=icerik_id)
        existing = IcerikKaydedenler.objects.filter(icerik=icerik, user=request.user)
        if existing.exists():
            existing.delete()
            kaydedildi = False
            _aktivite_sil(request.user, 'kayit', icerik=icerik)
        else:
            IcerikKaydedenler.objects.create(icerik=icerik, user=request.user)
            kaydedildi = True
            _aktivite_olustur(
                request.user, 'kayit',
                icerik=icerik,
                detay='İçeriği kaydettin',
            )
            # Kayit WEB tarafinda da rozet hesabina dahil degil; check
            # cagrisini cagirmiyoruz.
        return Response({'kaydedildi': kaydedildi})


class ProfilDetay(WriteScopedThrottleMixin, generics.RetrieveUpdateAPIView):
    queryset = Profil.objects.all()
    serializer_class = ProfilSerializer
    lookup_field = 'user_id'
    permission_classes = [AllowAny]
    # Throttle sadece PATCH'a uygulanir: profil okumasi herkese aciktir.
    throttle_scope = 'profil_yaz'
    parser_classes = [JSONParser, FormParser, MultiPartParser]
    http_method_names = ['get', 'patch', 'head', 'options']

    def get_object(self):
        user = get_object_or_404(User, pk=self.kwargs.get('user_id'))
        profile = ensure_user_profile(user)
        self.check_object_permissions(self.request, profile)
        return profile

    def update(self, request, *args, **kwargs):
        user_id = self.kwargs.get('user_id')
        request_user = getattr(request, 'user', None)

        if not getattr(request_user, 'is_authenticated', False):
            return Response(
                {'detail': 'Profilini güncellemek için giriş yapmalısın.'},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        if getattr(request_user, 'id', None) != int(user_id):
            return Response(
                {'detail': 'Bu profil bilgilerini güncelleme yetkiniz bulunmamaktadır.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        return super().update(request, *args, **kwargs)


class ProfilBenim(WriteScopedThrottleMixin, APIView):
    """Oturum acan kullanicinin KENDI profili (GET + PATCH).

    Neden ayri bir uc?
    Mobil istemci eskiden kendi profiline ulasmak icin JWT'yi istemci
    tarafinda cozup `user_id` cikarıyordu (`_tokendenKullaniciIdOku`). Bu,
    (a) istemci tarafinda JWT ic yapısina bagimlilik olusturuyordu ve
    (b) SimpleJWT claim sekli degistiginde sessizce bozuluyordu.

    Artik kimlik dogrudan sunucudan geliyor; istemci JWT icerigine hic
    bakmiyor. `GET /api/profil/` herkese acik degildir — oturum zorunlu.
    """
    permission_classes = [IsAuthenticated, IsActiveUser]
    throttle_scope = 'profil_yaz'
    parser_classes = [JSONParser, FormParser, MultiPartParser]

    def get(self, request):
        profile = ensure_user_profile(request.user)
        serializer = ProfilSerializer(profile, context={'request': request})
        return Response(serializer.data, status=status.HTTP_200_OK)

    def patch(self, request):
        profile = ensure_user_profile(request.user)
        serializer = ProfilSerializer(
            profile,
            data=request.data,
            partial=True,
            context={'request': request},
        )
        serializer.is_valid(raise_exception=True)
        profile = serializer.save()
        response_serializer = ProfilSerializer(profile, context={'request': request})
        return Response(response_serializer.data, status=status.HTTP_200_OK)


class _OwnerOnlyListMixin:
    """profil/<user_id>/ alt-listelerinde yalnızca profil sahibine izin verir."""

    def _ensure_owner(self):
        user = getattr(self.request, 'user', None)
        user_id = self.kwargs.get('user_id')
        if (
            not getattr(user, 'is_authenticated', False)
            or getattr(user, 'id', None) != user_id
        ):
            raise PermissionDenied(
                {'detail': 'Bu listeyi yalnızca profil sahibi görüntüleyebilir.'}
            )


class ProfilIcerikleri(generics.ListAPIView):
    """Kullanıcının paylaşımları - herkese açık."""

    serializer_class = IcerikListeSerializer
    pagination_class = OptionalPageNumberPagination

    def get_queryset(self):
        return Icerik.objects.filter(
            yazar_id=self.kwargs['user_id'],
            durum=YAYIN_DURUMU_YAYINDA,
        ).annotate(
            yorum_sayisi=Count('yorum', filter=Q(yorum__durum=YAYIN_DURUMU_YAYINDA)),
        ).order_by('-tarih')


class ProfilKaydedilenler(_OwnerOnlyListMixin, generics.ListAPIView):
    """Kullanıcının kaydettiği içerikler - yalnızca profil sahibi."""

    serializer_class = IcerikListeSerializer
    pagination_class = OptionalPageNumberPagination

    def get_queryset(self):
        self._ensure_owner()
        icerik_ids = list(
            IcerikKaydedenler.objects.filter(
                user_id=self.kwargs['user_id'],
            ).values_list('icerik_id', flat=True)
        )
        return Icerik.objects.filter(
            id__in=icerik_ids, durum=YAYIN_DURUMU_YAYINDA,
        ).annotate(
            yorum_sayisi=Count('yorum', filter=Q(yorum__durum=YAYIN_DURUMU_YAYINDA)),
        ).order_by('-tarih')


class ProfilBegeniler(_OwnerOnlyListMixin, generics.ListAPIView):
    """Kullanıcının beğendiği yorumlar - yalnızca profil sahibi."""

    serializer_class = YorumOzetSerializer
    pagination_class = OptionalPageNumberPagination

    def get_queryset(self):
        self._ensure_owner()
        yorum_ids = list(
            YorumBegenenler.objects.filter(
                user_id=self.kwargs['user_id'],
            ).values_list('yorum_id', flat=True)
        )
        return Yorum.objects.filter(
            id__in=yorum_ids,
            durum=YAYIN_DURUMU_YAYINDA,
            icerik__durum=YAYIN_DURUMU_YAYINDA,
        ).select_related(
            'icerik', 'yazar',
        ).order_by('-tarih')


class ProfilOnboard(WriteScopedThrottleMixin, APIView):
    permission_classes = [IsAuthenticated, IsActiveUser]
    throttle_scope = 'onboard'

    def patch(self, request):
        with transaction.atomic():
            profile = ensure_user_profile(request.user)
            serializer = OnboardingSerializer(profile, data=request.data)
            serializer.is_valid(raise_exception=True)
            profile = serializer.save()

        response_serializer = ProfilSerializer(profile, context={'request': request})
        return Response(response_serializer.data, status=status.HTTP_200_OK)

class YorumYanitlari(generics.ListAPIView):
    serializer_class = YorumSerializer
    permission_classes = [IsActiveUser, IsOnboardedUser]

    def get_queryset(self):
        yorum_id = self.kwargs['yorum_id']
        parent = Yorum.objects.only('icerik_id').filter(pk=yorum_id).first()
        self._parent_icerik_id = parent.icerik_id if parent is not None else None
        queryset = Yorum.objects.filter(
            parent_id=yorum_id, durum=YAYIN_DURUMU_YAYINDA,
        ).annotate(
            begeni_sayisi=Count('yorumbegenenler', distinct=True),
        ).order_by('tarih')
        self._selected_comment_ids = list(queryset.values_list('id', flat=True))
        return queryset

    def get_serializer_context(self):
        context = super().get_serializer_context()
        user = getattr(self.request, 'user', None)
        liked_ids = set()
        icerik_id = getattr(self, '_parent_icerik_id', None)
        if getattr(user, 'is_authenticated', False):
            if icerik_id is None:
                parent = Yorum.objects.only('icerik_id').filter(
                    pk=self.kwargs['yorum_id']
                ).first()
                icerik_id = parent.icerik_id if parent is not None else None
            if icerik_id is not None:
                liked_ids = set(
                    YorumBegenenler.objects.filter(
                        user=user,
                        yorum__icerik_id=icerik_id,
                    ).values_list('yorum_id', flat=True)
                )
        context['liked_yorum_ids'] = liked_ids
        if icerik_id is not None:
            comment_rows = list(
                Yorum.objects.filter(
                    icerik_id=icerik_id, durum=YAYIN_DURUMU_YAYINDA,
                ).values('id', 'parent_id', 'depth', 'tarih')
            )
            context.update(
                _build_comment_tree_meta(
                    comment_rows,
                    getattr(self, '_selected_comment_ids', None),
                )
            )
        return context


class BesinArama(generics.ListAPIView):
    serializer_class = BesinSerializer
    permission_classes = [IsAuthenticated, IsActiveUser, IsOnboardedUser]

    def get_queryset(self):
        query = self.request.query_params.get('q', '').strip()
        if not query:
            return Besin.objects.none()
        normalized_query = _normalize_food_text(query)
        return (
            Besin.objects
            .filter(
                Q(isim__icontains=query) |
                Q(isim_ingilizce__icontains=query) |
                Q(marka__icontains=query) |
                Q(barkod__icontains=query) |
                Q(kaynak_id__icontains=query) |
                Q(aliases__isim__icontains=query) |
                Q(aliases__normalized__icontains=normalized_query)
            )
            .exclude(quality_status='rejected')
            .annotate(search_rank=Case(
                When(barkod__iexact=query, then=Value(0)),
                When(kaynak_id__iexact=query, then=Value(0)),
                When(isim__iexact=query, then=Value(1)),
                When(aliases__normalized=normalized_query, then=Value(1)),
                When(isim__istartswith=query, then=Value(2)),
                default=Value(3),
                output_field=IntegerField(),
            ))
            .prefetch_related('porsiyonlar', 'aliases')
            # Siralama WEB beslenme_views.besin_ara ile AYNI olmali; yoksa ayni
            # sorgu sitede ve uygulamada farkli sirada listelenir. Once insan
            # onayi (is_verified), sonra mekanik kalite puani gelir.
            # Parite `AramaParityTests` ile kilitlidir.
            .order_by('search_rank', '-is_verified', '-quality_score', 'isim')
            .distinct()[:20]
        )

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        query = request.query_params.get('q', '').strip()
        if query:
            self._log_search(query, response.data)
        return response

    def _log_search(self, query, data):
        try:
            result_count = len(data) if isinstance(data, list) else 0
            top_id = data[0].get('id') if result_count else None
            _save_or_merge_search_log(
                user=self.request.user,
                query=query,
                normalized_query=_normalize_food_text(query),
                result_count=result_count,
                top_result_id=top_id,
                source='api',
            )
        except Exception:
            pass


class BesinSync(APIView):
    """Mobil yerel besin veritabani senkronu (offline arama icin tek kaynak).

    GET /api/besinler/sync/?since=<iso8601>&limit=&offset=
      - since yoksa  -> tum besinler (ilk tam senkron).
      - since varsa  -> updated_at > since olanlar (delta senkron).

    Siralama (updated_at, id) sabittir; sayfalama limit/offset ile yapilir.
    Mobil, bir senkron turunun ILK sayfasindaki 'server_time'i bir sonraki
    ?since= olarak saklar (sayfalar arasi degisen kayitlar bir sonraki turda
    yakalanir; id-bazli upsert sayesinde tekrar gelen kayit zararsizdir).
    """
    permission_classes = [IsAuthenticated, IsActiveUser]
    throttle_scope = 'besin_sync'

    DEFAULT_LIMIT = 1000
    MAX_LIMIT = 2000

    def get(self, request):
        server_time = timezone.now()
        qs = Besin.objects.all().prefetch_related('porsiyonlar', 'aliases').order_by('updated_at', 'id')

        since_raw = (request.query_params.get('since') or request.query_params.get('updated_since') or '').strip()
        if since_raw:
            since = parse_datetime(since_raw)
            if since is None:
                return Response(
                    {'hata': 'Gecersiz since degeri (ISO 8601 bekleniyor).',
                     'code': 'invalid_since'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if timezone.is_naive(since):
                since = timezone.make_aware(since, timezone.get_default_timezone())
            qs = qs.filter(updated_at__gt=since)

        limit = self._clamp_int(request.query_params.get('limit'), self.DEFAULT_LIMIT, 1, self.MAX_LIMIT)
        offset = self._clamp_int(request.query_params.get('offset'), 0, 0, None)

        total = qs.count()
        rows = list(qs[offset:offset + limit])
        data = BesinSyncSerializer(rows, many=True).data
        return Response({
            'results': data,
            'count': total,
            'returned': len(data),
            'offset': offset,
            'limit': limit,
            'has_more': offset + len(data) < total,
            'server_time': server_time.isoformat(),
        })

    @staticmethod
    def _clamp_int(raw, default, low, high):
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = default
        value = max(low, value)
        if high is not None:
            value = min(value, high)
        return value


class BesinAramaLogCreate(APIView):
    """Mobil offline aramada sonuç az/yok olduğunda fire-and-forget arama sinyali."""
    permission_classes = [IsAuthenticated, IsActiveUser]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'arama_log'

    def post(self, request):
        query = (request.data.get('query') or '').strip()
        if not query or len(query) > 160:
            return Response(
                {'error': 'query alanı 1-160 karakter olmalıdır.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        result_count = request.data.get('result_count', 0)
        try:
            result_count = max(0, int(result_count))
        except (ValueError, TypeError):
            result_count = 0

        source = request.data.get('source', 'mobile')
        if source not in ('mobile', 'web'):
            source = 'mobile'

        normalized = _normalize_food_text(query)[:180]

        _save_or_merge_search_log(
            user=request.user,
            query=query,
            normalized_query=normalized,
            result_count=result_count,
            source=source,
        )
        return Response(status=status.HTTP_201_CREATED)


class BesinKatkiCreate(APIView):
    """Kullanici besin onerilerini canonical tablo yerine staging kuyruğuna alir."""
    permission_classes = [IsAuthenticated, IsActiveUser, IsOnboardedUser]
    parser_classes = [JSONParser, FormParser]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'besin_katki'

    def post(self, request):
        try:
            kaynak, _, _ = stage_manual_contribution(
                request.data,
                user=request.user,
                submitted_from='mobile',
            )
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({
            'source_record_id': kaynak.id,
            'durum': kaynak.durum,
            'quality_score': kaynak.quality_score,
            'quality_status': kaynak.quality_status,
        }, status=status.HTTP_201_CREATED)


class BesinBarkodSorgula(APIView):
    """Barkodu once DB'de arar, yoksa OpenFoodFacts'tan stage/promote eder."""
    permission_classes = [IsAuthenticated, IsActiveUser, IsOnboardedUser]
    parser_classes = [JSONParser, FormParser]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'barkod_lookup'

    def post(self, request):
        barkod = request.data.get('barkod') or request.data.get('barcode')
        try:
            result = barcode_lookup(barkod, user=request.user, submitted_from='mobile')
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        kaynak = result.get('kaynak')
        besin = result.get('besin')
        payload = {'status': result['status']}
        if besin is not None:
            payload['besin'] = BesinSerializer(besin).data
        if kaynak is not None:
            payload.update({
                'source_record_id': kaynak.id,
                'durum': kaynak.durum,
                'quality_score': kaynak.quality_score,
                'quality_status': kaynak.quality_status,
            })
        if result.get('normalized'):
            payload['normalized'] = result['normalized']
        return Response(payload, status=status.HTTP_200_OK)


def _read_deploy_id():
    """CI'in bu deploy icin urettigi benzersiz kimlik (DEPLOY_ID dosyasi).

    Deploy dogrulamasi icin: CI, deploy'dan sonra /api/health/ yanitindaki
    degeri kendi urettigi degerle karsilastirir.
    """
    import os

    path = os.path.join(str(settings.BASE_DIR), 'DEPLOY_ID')
    try:
        with open(path, encoding='utf-8') as fh:
            return fh.read().strip()[:64]
    except OSError:
        return ''


class SaglikEndpoints(APIView):
    """Ucuz saglik ucu: `GET /api/health/`.

    Amaci iki katmanli:
      1. Deploy dogrulamasi — CI, deploy sonrasi bu ucu cagirip yeni kodun
         gercekten canliya ciktigini gorur. Diger bir yontem: FTP action'i
         hata verse bile site ESKI KODLA calismaya devam ediyor ve kimse
         fark etmiyordu.
      2. Uptime izleme — disaridan erisilebilen tek uc.

    Throttle UYGULANMAZ: saglik ucu herkese acik ve sik cagrilir; limit
    koymak monitoringi bozardi. Kullanici verisi dondurmez.
    """

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = []

    def get(self, request):
        return Response(
            {
                'status': 'ok',
                'service': 'fitrehber-api',
                'time': timezone.now().isoformat(),
                # CI'in bu deploy icin urettigi benzersiz kimlik. Canli
                # sunucudaki deger, CI'in kendi degeriyle ayni olmali; degilse
                # yeni kod canliya cikmamis demektir (site eski kodla calisir
                # ve HTTP 200 doner — sessiz basarisizlik).
                'deploy_id': _read_deploy_id(),
            },
            status=status.HTTP_200_OK,
        )


class OgunEkle(WriteScopedThrottleMixin, APIView):
    permission_classes = [IsAuthenticated, IsActiveUser, IsOnboardedUser]
    throttle_scope = 'beslenme_yaz'

    def post(self, request):
        data = request.data
        bugun = timezone.localdate()
        tarih_obj = parse_date(data.get('tarih') or '') or bugun
        if tarih_obj > bugun:
            return Response({'error': 'Gelecek tarihe kayıt eklenemez.'}, status=status.HTTP_400_BAD_REQUEST)
        tarih = tarih_obj.isoformat()
        ogun_tipi = data.get('ogun_tipi')
        miktar = _parse_decimal(data.get('miktar'), 'miktar')
        miktar_birimi = data.get('miktar_birimi') or 'g'
        besin_id = data.get('besin_id')
        besin_isim = (data.get('besin_isim') or '').strip()
        porsiyon_id = data.get('porsiyon_id')
        porsiyon = None

        if ogun_tipi not in {'sabah', 'ogle', 'aksam', 'atistirmalik'}:
            return Response({'error': 'Geçerli bir öğün tipi seçmelisiniz.'}, status=status.HTTP_400_BAD_REQUEST)
        if miktar <= 0 or miktar > _MAX_MIKTAR:
            return Response({'error': 'Miktar 0 ile 10000 arasında olmalıdır.'}, status=status.HTTP_400_BAD_REQUEST)

        if besin_id not in (None, ''):
            besin = get_object_or_404(Besin, pk=besin_id)
            besin_isim = besin.isim
            toplam_gram = miktar
            if porsiyon_id not in (None, '', 'g'):
                porsiyon = get_object_or_404(BesinPorsiyon, pk=porsiyon_id, besin=besin)
                toplam_gram = miktar * porsiyon.gram_esdegeri
                miktar_birimi = porsiyon.isim
            else:
                miktar_birimi = 'g'

            # Gram tavanı porsiyon çarpımından SONRA kontrol edilir; yukarıdaki
            # _MAX_MIKTAR kontrolü yalnız ham sayıya bakıyor ve 15 kg'lık bir
            # kaydı durduramıyordu.
            hata = _gram_hatasi(toplam_gram)
            if hata:
                return Response(
                    {'error': hata, 'field': 'miktar'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            kalori = int((Decimal(besin.kalori_100g) * toplam_gram) / Decimal('100'))
            protein = (besin.protein_100g * toplam_gram) / Decimal('100')
            karbonhidrat = (besin.karbonhidrat_100g * toplam_gram) / Decimal('100')
            yag = (besin.yag_100g * toplam_gram) / Decimal('100')
        else:
            if not besin_isim:
                return Response({'error': 'Besin ismi boş bırakılamaz.'}, status=status.HTTP_400_BAD_REQUEST)
            # Özel besinde birim her zaman gram, yani miktarın kendisi ağırlıktır.
            hata = _gram_hatasi(miktar)
            if hata:
                return Response(
                    {'error': hata, 'field': 'miktar'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            besin = None
            try:
                kalori = int(data.get('kalori', 0))
            except (TypeError, ValueError):
                return Response({'error': 'Kalori geçerli bir sayı olmalıdır.'}, status=status.HTTP_400_BAD_REQUEST)
            protein = _parse_decimal(data.get('protein'), 'protein', default='0.0')
            karbonhidrat = _parse_decimal(data.get('karbonhidrat'), 'karbonhidrat', default='0.0')
            yag = _parse_decimal(data.get('yag'), 'yag', default='0.0')

            # Negatif makro injection korumasi — custom food path'inde kullanici
            # ham deger gonderebilir. Pozitif veya sifir olmali, aksi halde
            # _gunluk_toplami_guncelle agreganini bozar (data sabotaj).
            if kalori < 0:
                return Response(
                    {'error': 'Kalori negatif olamaz.', 'field': 'kalori'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if protein < 0:
                return Response(
                    {'error': 'Protein negatif olamaz.', 'field': 'protein'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if karbonhidrat < 0:
                return Response(
                    {'error': 'Karbonhidrat negatif olamaz.', 'field': 'karbonhidrat'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if yag < 0:
                return Response(
                    {'error': 'Yag negatif olamaz.', 'field': 'yag'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # Üst sınırı da burada söyle. Aşağıdaki _clamp_makro sessizce
            # 9999.9'a çekiyordu; kullanıcı yanlış sayıyı doğru sanıyordu.
            hata = _makro_hatasi(protein, karbonhidrat, yag)
            if hata:
                return Response(
                    {'error': hata},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # Üst sınır clamp'leri (WEB ile parite): makro DecimalField(5,1) taşmasını
        # ve aşırı değerleri engeller. Her iki yola da (verified + custom) uygulanır.
        kalori = max(0, min(kalori, _MAX_KALORI))
        protein = _clamp_makro(protein)
        karbonhidrat = _clamp_makro(karbonhidrat)
        yag = _clamp_makro(yag)

        with transaction.atomic():
            ogun_kaydi = OgunKaydi.objects.create(
                user=request.user,
                tarih=tarih,
                ogun_tipi=ogun_tipi,
                besin=besin,
                porsiyon=porsiyon,
                besin_isim=besin_isim,
                miktar=miktar,
                miktar_birimi=miktar_birimi,
                kalori=kalori,
                protein=protein,
                karbonhidrat=karbonhidrat,
                yag=yag,
            )
            _gunluk_toplami_guncelle(request.user, tarih)

        serializer = OgunKaydiSerializer(ogun_kaydi)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class OgunSil(WriteScopedThrottleMixin, APIView):
    permission_classes = [IsAuthenticated, IsActiveUser, IsOnboardedUser]
    throttle_scope = 'beslenme_yaz'

    def delete(self, request, pk):
        ogun_kaydi = get_object_or_404(OgunKaydi, pk=pk, user=request.user)
        tarih = ogun_kaydi.tarih
        with transaction.atomic():
            ogun_kaydi.delete()
            _gunluk_toplami_guncelle(request.user, tarih)
        return Response(status=status.HTTP_204_NO_CONTENT)


class OgunGuncelle(WriteScopedThrottleMixin, APIView):
    """Tek atomic PATCH ile bir OgunKaydi'nin miktar+makro alanlarini gunceller.

    Eski 'POST + DELETE' iki-istek workflow'unun atomic
    olmamasi (network kesilirse duplicate kayit kalir) sebebiyle eklendi.
    Mobil tek istek atar, sunucu transaction.atomic() icinde tum islemi
    yurutur.

    Davranis:
      - Dogrulanmis besin (besin FK var) -> yeni miktara gore makro
        otomatik yeniden hesaplanir (besin.kalori_100g vb. uzerinden).
        Istemci makro override gondersin de gondermesin, sunucu yetkili.
      - Custom food (besin=None) -> istemci yeni makrolari acikca
        gondermeli; ayrica negatif validasyondan gecer.
      - Hicbir durumda 'kalori_kcal' icin sunucu agregasi bozulamaz —
        _gunluk_toplami_guncelle select_for_update lock'u altinda tekrar
        hesaplanir.
    """
    permission_classes = [IsAuthenticated, IsActiveUser, IsOnboardedUser]
    throttle_scope = 'beslenme_yaz'

    def patch(self, request, pk):
        ogun_kaydi = get_object_or_404(OgunKaydi, pk=pk, user=request.user)

        # Yeni miktar — zorunlu, pozitif.
        miktar_raw = request.data.get('miktar')
        if miktar_raw in (None, ''):
            return Response(
                {'error': "Miktar alani zorunludur.", 'field': 'miktar'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            yeni_miktar = _parse_decimal(miktar_raw, 'miktar')
        except ValidationError as exc:
            return Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)
        if yeni_miktar <= 0 or yeni_miktar > _MAX_MIKTAR:
            return Response(
                {'error': 'Miktar 0 ile 10000 arasında olmalıdır.', 'field': 'miktar'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Verified vs custom yolun belirlenmesi: ogun_kaydi.besin FK'sina
        # bakiyoruz. Istemci tarafindan degistirilemez.
        if ogun_kaydi.besin_id is not None:
            besin = ogun_kaydi.besin
            porsiyon_id = request.data.get('porsiyon_id')
            if 'porsiyon_id' in request.data:
                if porsiyon_id in (None, '', 'g'):
                    porsiyon = None
                    miktar_birimi = 'g'
                    toplam_gram = yeni_miktar
                else:
                    porsiyon = get_object_or_404(BesinPorsiyon, pk=porsiyon_id, besin=besin)
                    miktar_birimi = porsiyon.isim
                    toplam_gram = yeni_miktar * porsiyon.gram_esdegeri
            else:
                porsiyon = ogun_kaydi.porsiyon
                if porsiyon:
                    miktar_birimi = porsiyon.isim
                    toplam_gram = yeni_miktar * porsiyon.gram_esdegeri
                else:
                    miktar_birimi = ogun_kaydi.miktar_birimi or 'g'
                    toplam_gram = yeni_miktar

            hata = _gram_hatasi(toplam_gram)
            if hata:
                return Response(
                    {'error': hata, 'field': 'miktar'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            yeni_kalori = int((Decimal(besin.kalori_100g) * toplam_gram) / Decimal('100'))
            yeni_protein = (besin.protein_100g * toplam_gram) / Decimal('100')
            yeni_karbonhidrat = (besin.karbonhidrat_100g * toplam_gram) / Decimal('100')
            yeni_yag = (besin.yag_100g * toplam_gram) / Decimal('100')
        else:
            # Özel besinde birim gramdır; miktarın kendisi ağırlık demektir.
            hata = _gram_hatasi(yeni_miktar)
            if hata:
                return Response(
                    {'error': hata, 'field': 'miktar'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # Custom food: makrolar payload'dan, yoksa eski deger uzerinden
            # oran ile olcekle (geri uyumluluk — mobil sadece miktar
            # gonderirse veri kaybi olmasin).
            data = request.data
            if 'kalori' in data and data.get('kalori') not in (None, ''):
                try:
                    yeni_kalori = int(data.get('kalori'))
                except (TypeError, ValueError):
                    return Response(
                        {'error': 'Kalori geçerli bir sayı olmalıdır.',
                         'field': 'kalori'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
            else:
                oran = yeni_miktar / ogun_kaydi.miktar if ogun_kaydi.miktar else Decimal('1')
                yeni_kalori = int(Decimal(ogun_kaydi.kalori) * oran)

            def _macro(key):
                raw = data.get(key)
                if raw not in (None, ''):
                    return _parse_decimal(raw, key)
                # Fallback: eski deger * (yeni_miktar / eski_miktar)
                if ogun_kaydi.miktar:
                    return getattr(ogun_kaydi, key) * (yeni_miktar / ogun_kaydi.miktar)
                return getattr(ogun_kaydi, key)

            try:
                yeni_protein = _macro('protein')
                yeni_karbonhidrat = _macro('karbonhidrat')
                yeni_yag = _macro('yag')
            except ValidationError as exc:
                return Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)

            # Negatif makro injection korumasi (OgunEkle ile ayni).
            if yeni_kalori < 0:
                return Response(
                    {'error': 'Kalori negatif olamaz.', 'field': 'kalori'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if yeni_protein < 0:
                return Response(
                    {'error': 'Protein negatif olamaz.', 'field': 'protein'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if yeni_karbonhidrat < 0:
                return Response(
                    {'error': 'Karbonhidrat negatif olamaz.', 'field': 'karbonhidrat'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if yeni_yag < 0:
                return Response(
                    {'error': 'Yag negatif olamaz.', 'field': 'yag'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # Üst sınırı da söyle. Ölçekleme sonucu tavanı aşabilir (küçük
            # miktarlı, yüksek makrolu bir kayıt büyütülürse). Aşağıdaki
            # _clamp_makro sessizce kırpıyordu.
            hata = _makro_hatasi(yeni_protein, yeni_karbonhidrat, yeni_yag)
            if hata:
                return Response(
                    {'error': hata},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # Üst sınır clamp'leri (WEB ile parite): makro taşmasını engeller.
        yeni_kalori = max(0, min(yeni_kalori, _MAX_KALORI))
        yeni_protein = _clamp_makro(yeni_protein)
        yeni_karbonhidrat = _clamp_makro(yeni_karbonhidrat)
        yeni_yag = _clamp_makro(yeni_yag)

        with transaction.atomic():
            ogun_kaydi.miktar = yeni_miktar
            if ogun_kaydi.besin_id is not None:
                ogun_kaydi.porsiyon = porsiyon
                ogun_kaydi.miktar_birimi = miktar_birimi
            ogun_kaydi.kalori = yeni_kalori
            ogun_kaydi.protein = yeni_protein
            ogun_kaydi.karbonhidrat = yeni_karbonhidrat
            ogun_kaydi.yag = yeni_yag
            ogun_kaydi.save(update_fields=[
                'miktar', 'porsiyon', 'miktar_birimi', 'kalori', 'protein', 'karbonhidrat', 'yag',
            ])
            _gunluk_toplami_guncelle(request.user, ogun_kaydi.tarih)

        serializer = OgunKaydiSerializer(ogun_kaydi)
        return Response(serializer.data, status=status.HTTP_200_OK)


class BeslenmeSuDetay(APIView):
    permission_classes = [IsAuthenticated, IsActiveUser, IsOnboardedUser]

    def get(self, request):
        bugun = timezone.localdate()
        tarih = parse_date(request.query_params.get('tarih') or '') or bugun
        if tarih > bugun:
            return Response(
                {'error': 'Gelecek tarihe kayıt görüntülenemez.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        
        record, created = GunlukBeslenmeSu.objects.get_or_create(
            user=request.user,
            tarih=tarih,
            defaults={
                'su_ml': 0,
                'kalori_kcal': 0,
                'protein_g': Decimal('0.0'),
                'karbonhidrat_g': Decimal('0.0'),
                'yag_g': Decimal('0.0'),
            }
        )

        ogun_kayitlari = OgunKaydi.objects.filter(
            user=request.user,
            tarih=tarih,
        ).select_related('besin', 'porsiyon').order_by('ogun_tipi', 'id')
        grouped_ogunler = {'sabah': [], 'ogle': [], 'aksam': [], 'atistirmalik': []}
        for kayit in ogun_kayitlari:
            grouped_ogunler.setdefault(kayit.ogun_tipi, []).append(kayit)
        ogunler = {
            ogun_tipi: OgunKaydiSerializer(kayitlar, many=True).data
            for ogun_tipi, kayitlar in grouped_ogunler.items()
        }

        serializer = GunlukBeslenmeSuSerializer(record, context={'ogunler': ogunler})
        return Response(serializer.data)

    def post(self, request):
        bugun = timezone.localdate()
        tarih = parse_date(request.data.get('tarih') or '') or bugun
        if tarih > bugun:
            return Response(
                {'error': 'Gelecek tarihe kayıt eklenemez.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            # Önce kaydı oluştur (eş zamanlı INSERT çakışmalarına dayanıklı).
            # select_for_update() var olmayan satırı kilitleyemez; bu nedenle
            # get_or_create önce çalışır, ardından mevcut satır kilitlenir.
            record, created = GunlukBeslenmeSu.objects.get_or_create(
                user=request.user,
                tarih=tarih,
                defaults={
                    'su_ml': 0,
                    'kalori_kcal': 0,
                    'protein_g': Decimal('0.0'),
                    'karbonhidrat_g': Decimal('0.0'),
                    'yag_g': Decimal('0.0'),
                }
            )
            # Kayıt artık kesinlikle mevcut; şimdi güvenle kilitle.
            record = GunlukBeslenmeSu.objects.select_for_update().get(pk=record.pk)

            su_ml = request.data.get('su_ml')
            if su_ml is not None:
                try:
                    su_delta = int(su_ml)
                except (TypeError, ValueError):
                    return Response(
                        {'error': 'Geçersiz su miktarı.'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                # Negatif eksiltme destekli; toplam [0, 100000] araliginda tutulur
                # (WEB ile parite — ust sinir tasmasini engeller).
                record.su_ml = max(0, min(record.su_ml + su_delta, _MAX_SU_ML))

            kalori_kcal = request.data.get('kalori_kcal')
            if kalori_kcal is not None:
                record.kalori_kcal += int(kalori_kcal)
                record.protein_g += Decimal(str(request.data.get('protein_g', '0.0')))
                record.karbonhidrat_g += Decimal(str(request.data.get('karbonhidrat_g', '0.0')))
                record.yag_g += Decimal(str(request.data.get('yag_g', '0.0')))

            record.save()

        serializer = GunlukBeslenmeSuSerializer(record)
        return Response(serializer.data, status=status.HTTP_200_OK if not created else status.HTTP_201_CREATED)


class OgunKopyala(WriteScopedThrottleMixin, APIView):
    """Bir önceki günün öğünlerini seçili (boş) güne kopyalar — WEB parite.

    Kurallar: hedef gün gelecekte olamaz; kaynak = hedef-1 gün; kaynak boşsa
    veya hedef günde zaten kayıt varsa 400.
    """
    permission_classes = [IsAuthenticated, IsActiveUser, IsOnboardedUser]
    throttle_scope = 'beslenme_yaz'

    def post(self, request):
        bugun = timezone.localdate()
        hedef_tarih = parse_date(request.data.get('tarih') or '') or bugun
        if hedef_tarih > bugun:
            return Response(
                {'error': 'Gelecek günlere öğün kopyalanamaz.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        kaynak_tarih = hedef_tarih - timedelta(days=1)
        kaynaklar = list(
            OgunKaydi.objects.filter(user=request.user, tarih=kaynak_tarih).order_by('id')
        )
        if not kaynaklar:
            return Response(
                {'error': 'Kopyalanacak önceki gün öğünü bulunamadı.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if OgunKaydi.objects.filter(user=request.user, tarih=hedef_tarih).exists():
            return Response(
                {'error': 'Bu günde zaten öğün kaydı var.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            OgunKaydi.objects.bulk_create([
                OgunKaydi(
                    user=request.user,
                    tarih=hedef_tarih,
                    ogun_tipi=k.ogun_tipi,
                    besin_id=k.besin_id,
                    porsiyon_id=k.porsiyon_id,
                    besin_isim=k.besin_isim,
                    miktar=k.miktar,
                    miktar_birimi=k.miktar_birimi,
                    kalori=k.kalori,
                    protein=k.protein,
                    karbonhidrat=k.karbonhidrat,
                    yag=k.yag,
                )
                for k in kaynaklar
            ])
            _gunluk_toplami_guncelle(request.user, hedef_tarih)

        return Response(
            {'kopyalanan': len(kaynaklar), 'tarih': hedef_tarih.isoformat()},
            status=status.HTTP_201_CREATED,
        )


class SonKullanilanBesinler(APIView):
    """Kullanıcının son kullandığı benzersiz besinleri hızlı ekleme için döner — WEB parite."""
    permission_classes = [IsAuthenticated, IsActiveUser, IsOnboardedUser]

    LIMIT = 8

    def get(self, request):
        son_kayitlar = (
            OgunKaydi.objects
            .filter(user=request.user)
            .select_related('besin', 'porsiyon')
            .order_by('-tarih', '-id')[:80]
        )
        gorulen = set()
        sonuc = []
        for k in son_kayitlar:
            anahtar = (
                ('besin', k.besin_id) if k.besin_id
                else ('custom', (k.besin_isim or '').strip().lower())
            )
            if anahtar in gorulen:
                continue
            gorulen.add(anahtar)
            item = {
                'besin_id': k.besin_id,
                'porsiyon_id': k.porsiyon_id,
                'isim': k.besin_isim,
                'miktar': float(k.miktar),
                'miktar_birimi': k.miktar_birimi,
                'kalori': k.kalori,
                'protein': float(k.protein),
                'karbonhidrat': float(k.karbonhidrat),
                'yag': float(k.yag),
                'verified': k.besin_id is not None,
            }
            if k.besin_id and k.besin:
                item['kalori_100g'] = k.besin.kalori_100g
                item['protein_100g'] = float(k.besin.protein_100g)
                item['karbonhidrat_100g'] = float(k.besin.karbonhidrat_100g)
                item['yag_100g'] = float(k.besin.yag_100g)
                if k.porsiyon_id and k.porsiyon:
                    item['porsiyon_isim'] = k.porsiyon.isim
                    item['porsiyon_gram_esdegeri'] = float(k.porsiyon.gram_esdegeri)
            sonuc.append(item)
            if len(sonuc) >= self.LIMIT:
                break
        return Response({'sonuclar': sonuc})
