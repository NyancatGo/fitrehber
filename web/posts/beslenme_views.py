"""Web beslenme takibi: sayfa + JSON endpoint'leri.

Sunucu mantigi (toplam yeniden hesaplama, makro hesabi, ogun ekle/sil/guncelle,
su ekle) mobil API'deki `fitrehber-api/api/views.py` ile birebir ayni davranisi
uretir; tek fark session-auth (login_required) + CSRF kullanmasidir. Gunluk
toplam agregasyonu `_gunluk_toplami_guncelle` icinde row-level lock altinda
yeniden hesaplanir, boylece eszamanli ekle/sil yarisi tutar tutmaz.
"""
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Case, IntegerField, Q, Sum, Value, When
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .decorators import check_timeout

from .beslenme_hesaplayici import beslenme_hedefleri
from .besin_sources import stage_manual_contribution
from .besin_quality import normalize_food_text
from .models import Besin, BesinAramaLog, GunlukBeslenmeSu, OgunKaydi, BesinPorsiyon

OGUN_TIPLERI = ('sabah', 'ogle', 'aksam', 'atistirmalik')
# Makro alanlari: max_digits=5, decimal_places=1 -> en fazla 9999.9
_MAX_MAKRO = Decimal('9999.9')
_MAX_KALORI = 2147483647
# Girilebilecek ham sayi tavani. Bu YALNIZ miktar alanini (DecimalField(6,1),
# yani 99999.9) guvenli araliktan tasirmamak icin var; anlamli kontrol
# asagidaki gram tavanidir.
_MAX_MIKTAR = Decimal('10000')
# Tek kayitta izin verilen GERCEK AGIRLIK. Asil kontrol budur.
#
# Eskiden yalniz `miktar` (kac tane) sinirlaniyordu ve porsiyonun kac gram
# ettigi hesaba katilmiyordu. Sonuc: 1000 "Yemek Kasigi" (15 kg, 59.700 kcal)
# sorunsuz kaydedilebiliyordu — bu kayit uretim verisinde gercekten var.
#
# 5 kg bilerek genis: veritabaninda 2.5 L'lik icecek paketleri var (Paket
# (2500 g)), 1 kg tavuk mesru bir giris. Amac insani kisitlamak degil, yazim
# hatasini yakalamak. Adet bazli ayri bir tavan KOYULMADI: adet sayisi tek
# basina hicbir sey ifade etmiyor (122 dilim pastirma = 610 g, tamamen normal),
# gram ifade ediyor.
_MAX_TOPLAM_GRAM = Decimal('5000')


# ---------------------------------------------------------------------------
# Yardimcilar
# ---------------------------------------------------------------------------

def _parse_decimal(raw, field='deger'):
    """Metni Decimal'e cevirir; virgullu girisleri de kabul eder."""
    if raw in (None, ''):
        raise ValueError(f'{field} zorunludur.')
    try:
        deger = Decimal(str(raw).replace(',', '.'))
    except (InvalidOperation, ValueError):
        raise ValueError(f'{field} gecerli bir sayi olmali.')
    # Decimal('NaN')/Decimal('Infinity') gecerlidir; ama sonraki <,> kiyaslarinda
    # decimal.InvalidOperation (ValueError degil) firlatip 500'e dusurur. Burada
    # kullanici hatasi olarak ele al.
    if not deger.is_finite():
        raise ValueError(f'{field} gecerli bir sayi olmali.')
    return deger


def _clamp_makro(value):
    """Son care emniyet supabi — DB tasmasini engeller, tek basina yeterli DEGIL.

    Gram tavani devreye girdikten sonra veritabani besinlerinde bu fonksiyon
    artik hic tetiklenemez (5000 g x en yuksek makro 100 g/100g = 5000 g,
    tavan 9999.9). Kullanicinin makroyu elle yazdigi "ozel besin" yolunda ise
    kirpma yerine ACIK HATA verilir; bkz. `_makro_hatasi`. Sessiz kirpma
    kullaniciya yanlis sayiyi dogru gibi gosteriyordu.
    """
    if value < 0:
        return Decimal('0.0')
    return value if value <= _MAX_MAKRO else _MAX_MAKRO


def _gram_hatasi(toplam_gram):
    """Tek kayitta izin verilen agirlik asildiysa kullanici mesajini dondurur.

    Kontrol `miktar` sayisina degil, porsiyon gramajiyla carpildiktan SONRA
    ortaya cikan gercek agirliga bakar. Sira onemli: eski kod once sayiyi
    dogruluyor, sonra carpiyordu; carpimin sonucunu kimse kontrol etmiyordu.
    """
    if toplam_gram > _MAX_TOPLAM_GRAM:
        return (
            'Tek kayıtta en fazla 5 kg girebilirsin. '
            'Daha fazla yediysen parça parça ekle.'
        )
    return None


def _makro_hatasi(protein, karbonhidrat, yag):
    """Elle girilen makrolari dogrular; gecerliyse None doner.

    Yalniz "ozel besin" yolunda kullanilir — orada degerleri kullanici yazar.
    Veritabanindan gelen besinlerde makro hesaplanir, dogrulamaya gerek yoktur.
    """
    for ad, deger in (('Protein', protein), ('Karbonhidrat', karbonhidrat), ('Yağ', yag)):
        if deger < 0:
            return f'{ad} negatif olamaz.'
        if deger > _MAX_MAKRO:
            return f'{ad} en fazla {_MAX_MAKRO} g olabilir.'
    return None


def _parse_tarih(raw):
    """`YYYY-MM-DD` metnini date'e cevirir; gecersizse bugun doner."""
    if not raw:
        return timezone.localdate()
    try:
        return datetime.strptime(raw, '%Y-%m-%d').date()
    except (ValueError, TypeError):
        return timezone.localdate()


def _gunluk_toplami_guncelle(user, tarih):
    """Kullanicinin o gune ait kalori/makro toplamini lock altinda yeniden hesaplar.

    Kaynak: fitrehber-api/api/views.py `_gunluk_toplami_guncelle`. Cagiran kod
    transaction.atomic() icinde olmali (select_for_update gereksinimi).
    """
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
    record = GunlukBeslenmeSu.objects.select_for_update().get(user=user, tarih=tarih)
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


def _kayit_to_dict(k, porsiyonlar=None):
    return {
        'id': k.id,
        'besin_id': k.besin_id,
        'porsiyon_id': k.porsiyon_id,
        'porsiyon': {
            'id': k.porsiyon_id,
            'isim': k.porsiyon.isim,
            'gram_esdegeri': float(k.porsiyon.gram_esdegeri),
            'varsayilan': k.porsiyon.varsayilan,
            'sira': k.porsiyon.sira,
        } if k.porsiyon_id and k.porsiyon else None,
        'porsiyonlar': porsiyonlar if porsiyonlar is not None else [],
        'besin_isim': k.besin_isim,
        'miktar': float(k.miktar),
        'miktar_birimi': k.miktar_birimi,
        'kalori': k.kalori,
        'protein': float(k.protein),
        'karbonhidrat': float(k.karbonhidrat),
        'yag': float(k.yag),
        'verified': k.besin_id is not None,
    }


def _gun_verisi(user, tarih):
    """Bir gunun ozet + ogun kayitlarini JSON'a uygun dict olarak dondurur."""
    kayitlar = list(OgunKaydi.objects.filter(user=user, tarih=tarih).select_related('porsiyon').order_by('id'))
    onceki_gun_ogun_sayisi = OgunKaydi.objects.filter(user=user, tarih=tarih - timedelta(days=1)).count()
    # Duzenle modalinda ekle modaliyla ayni porsiyon seceneklerini gosterebilmek icin
    # her verified kaydinin besininin tum porsiyonlarini bulk olarak yukle.
    porsiyon_map = {}
    besin_ids = {k.besin_id for k in kayitlar if k.besin_id}
    if besin_ids:
        for p in BesinPorsiyon.objects.filter(besin_id__in=besin_ids).order_by('sira', 'id'):
            porsiyon_map.setdefault(p.besin_id, []).append({
                'id': p.id,
                'isim': p.isim,
                'gram_esdegeri': float(p.gram_esdegeri),
                'varsayilan': p.varsayilan,
                'sira': p.sira,
            })
    ogunler = {tip: [] for tip in OGUN_TIPLERI}
    for k in kayitlar:
        plist = porsiyon_map.get(k.besin_id, []) if k.besin_id else []
        ogunler.setdefault(k.ogun_tipi, []).append(_kayit_to_dict(k, porsiyonlar=plist))

    gun = GunlukBeslenmeSu.objects.filter(user=user, tarih=tarih).first()
    return {
        'tarih': tarih.strftime('%Y-%m-%d'),
        'su_ml': gun.su_ml if gun else 0,
        'toplam': {
            'kalori': gun.kalori_kcal if gun else 0,
            'protein': float(gun.protein_g) if gun else 0.0,
            'karbonhidrat': float(gun.karbonhidrat_g) if gun else 0.0,
            'yag': float(gun.yag_g) if gun else 0.0,
        },
        'ogunler': ogunler,
        'onceki_gun_ogun_sayisi': onceki_gun_ogun_sayisi,
    }


def _son_kullanilan_besinler(user, limit=8):
    """Kullanicinin son kullandigi benzersiz besinleri hizli ekleme icin dondurur."""
    son_kayitlar = (
        OgunKaydi.objects
        .filter(user=user)
        .select_related('besin', 'porsiyon')
        .order_by('-tarih', '-id')[:80]
    )
    gorulen = set()
    sonuc = []
    for kayit in son_kayitlar:
        key = ('besin', kayit.besin_id) if kayit.besin_id else ('custom', kayit.besin_isim.strip().lower())
        if key in gorulen:
            continue
        gorulen.add(key)
        item = {
            'isim': kayit.besin_isim,
            'miktar': float(kayit.miktar),
            'miktar_birimi': kayit.miktar_birimi,
            'kalori': kayit.kalori,
            'protein': float(kayit.protein),
            'karbonhidrat': float(kayit.karbonhidrat),
            'yag': float(kayit.yag),
            'verified': kayit.besin_id is not None,
        }
        if kayit.besin_id and kayit.besin:
            item.update({
                'besin_id': kayit.besin_id,
                'marka': kayit.besin.marka or '',
                'kalori_100g': kayit.besin.kalori_100g,
                'protein_100g': float(kayit.besin.protein_100g),
                'karbonhidrat_100g': float(kayit.besin.karbonhidrat_100g),
                'yag_100g': float(kayit.besin.yag_100g),
            })
            if kayit.porsiyon_id and kayit.porsiyon:
                item.update({
                    'porsiyon_id': kayit.porsiyon_id,
                    'porsiyon_isim': kayit.porsiyon.isim,
                    'porsiyon_gram_esdegeri': float(kayit.porsiyon.gram_esdegeri),
                })
        sonuc.append(item)
        if len(sonuc) >= limit:
            break
    return sonuc


# ---------------------------------------------------------------------------
# Sayfa
# ---------------------------------------------------------------------------

@login_required(login_url='/giris/')
def beslenme(request):
    """Beslenme takibi ana sayfasi (bugun acilis)."""
    profil = getattr(request.user, 'profil', None)
    hedefler = beslenme_hedefleri(profil)
    bugun = timezone.localdate()
    veri = _gun_verisi(request.user, bugun)
    profil_eksik = not (profil and profil.boy and profil.kilo)

    context = {
        'hedefler': hedefler,
        'veri': veri,
        'bugun': bugun.strftime('%Y-%m-%d'),
        'profil_eksik': profil_eksik,
        'son_besinler': _son_kullanilan_besinler(request.user),
    }
    return render(request, 'beslenme.html', context)


# ---------------------------------------------------------------------------
# JSON endpoint'leri
# ---------------------------------------------------------------------------

@login_required(login_url='/giris/')
def beslenme_gun(request):
    """Secili gunun ozet+ogunlerini JSON dondurur (gun degistirmede reload yok)."""
    tarih = _parse_tarih(request.GET.get('tarih'))
    return JsonResponse(_gun_verisi(request.user, tarih))


@login_required(login_url='/giris/')
def besin_ara(request):
    """Besin tablosunda web/API/mobile paritesiyle arar; dogrulanmislar once."""
    query = (request.GET.get('q') or '').strip()
    if len(query) < 2:
        return JsonResponse({'sonuclar': []})
    normalized_query = normalize_food_text(query)
    besinler = (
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
        .order_by('search_rank', '-is_verified', '-quality_score', 'isim')
        .distinct()[:20]
    )
    besinler = list(besinler)
    sonuclar = [{
        'id': b.id,
        'isim': b.isim,
        'marka': b.marka or '',
        'kalori_100g': b.kalori_100g,
        'protein_100g': float(b.protein_100g),
        'karbonhidrat_100g': float(b.karbonhidrat_100g),
        'yag_100g': float(b.yag_100g),
        'verified': b.is_verified,
        'quality_score': b.quality_score,
        'quality_status': b.quality_status,
        'source_type': b.source_type,
        'aliases': [a.isim for a in b.aliases.all()],
        'porsiyonlar': [{
            'id': p.id,
            'isim': p.isim,
            'gram_esdegeri': float(p.gram_esdegeri),
            'varsayilan': p.varsayilan,
            'sira': p.sira,
        } for p in b.porsiyonlar.all()],
    } for b in besinler]
    _log_besin_arama(request, query, besinler)
    return JsonResponse({'sonuclar': sonuclar})


# Ayni yazim dizisinin tek kayitta toplanacagi zaman penceresi. Kullanici bu
# sureden uzun duraklarsa yeni bir arama sayilir.
_ARAMA_LOG_BIRLESTIRME_PENCERESI = timedelta(seconds=15)


def _ayni_yazim_dizisi(onceki, yeni):
    """Iki sorgu ayni yazim eyleminin adimlari mi?

    Biri digerinin oneki ise evet: ileri yazim ("bah" -> "bahs") ve geri silme
    ("bahs" -> "bah") ayni diziye ait sayilir.
    """
    a = normalize_food_text(onceki)
    b = normalize_food_text(yeni)
    if not a or not b:
        return False
    return a.startswith(b) or b.startswith(a)


def _log_besin_arama(request, query, besinler):
    """Aramayi kaydeder; ayni yazim dizisini TEK kayitta toplar.

    Canli arama her tus vurusunda istek attigi icin naif loglama
    "ba", "bah", "bahs", "bahs p" seklinde dort ayri satir uretiyordu. Prod
    olcumunde benzersiz sorgularin %59'u baska bir sorgunun onekiydi; yani
    `aggregate_arama_ihtiyaclari` niyeti degil tus vurusunu sayiyordu ve
    "kullanici neyi bulamiyor" sinyali kullanilamaz haldeydi.

    Cozum: ayni kullanicinin son kaydi bu sorguyla ayni yazim dizisindense ve
    pencere icindeyse yeni satir acmak yerine onu guncelleriz. Boylece dizi,
    kullanicinin YERLESTIGI son sorguyu tasiyan tek kayda dönüşür.

    Sunucu tarafinda cozuldu cunku ayni duzeltme mobil icin de gecerli olmali
    ve mobil tarafta istemci degisikligi magaza surumu gerektiriyor.
    """
    try:
        sonuc_sayisi = min(len(besinler), 32767)
        ilk_sonuc = besinler[0] if besinler else None
        kullanici = request.user if request.user.is_authenticated else None

        if kullanici is not None:
            simdi = timezone.now()
            son = (
                BesinAramaLog.objects
                .filter(
                    user=kullanici,
                    source='web',
                    created_at__gte=simdi - _ARAMA_LOG_BIRLESTIRME_PENCERESI,
                )
                .order_by('-created_at')
                .first()
            )
            if son is not None and _ayni_yazim_dizisi(son.query, query):
                son.query = query[:160]
                son.result_count = sonuc_sayisi
                son.top_result = ilk_sonuc
                # created_at auto_now_add oldugu icin insert disinda kendiliginden
                # guncellenmez; pencerenin yazdikca kaymasi icin elle set ediyoruz.
                son.created_at = simdi
                son.save(update_fields=[
                    'query', 'normalized_query', 'result_count',
                    'top_result', 'created_at',
                ])
                return

        BesinAramaLog.objects.create(
            user=kullanici,
            query=query[:160],
            result_count=sonuc_sayisi,
            top_result=ilk_sonuc,
            source='web',
        )
    except Exception:
        pass


@login_required(login_url='/giris/')
@require_POST
def besin_katki(request):
    """Kullanici onerilerini canonical Besin yerine staging kuyruğuna alir."""
    payload = {
        'isim': request.POST.get('isim'),
        'marka': request.POST.get('marka'),
        'barkod': request.POST.get('barkod'),
        'kalori_100g': request.POST.get('kalori_100g'),
        'protein_100g': request.POST.get('protein_100g'),
        'karbonhidrat_100g': request.POST.get('karbonhidrat_100g'),
        'yag_100g': request.POST.get('yag_100g'),
        'sodyum_100g': request.POST.get('sodyum_100g'),
        'potasyum_100g': request.POST.get('potasyum_100g'),
        'kolesterol_100g': request.POST.get('kolesterol_100g'),
        'lif_100g': request.POST.get('lif_100g'),
        'seker_100g': request.POST.get('seker_100g'),
        'doymus_yag_100g': request.POST.get('doymus_yag_100g'),
    }
    try:
        kaynak, _, _ = stage_manual_contribution(
            payload,
            submitted_by=request.user,
            submitted_from='web',
        )
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    return JsonResponse({
        'source_record_id': kaynak.id,
        'durum': kaynak.durum,
        'quality_score': kaynak.quality_score,
        'quality_status': kaynak.quality_status,
    }, status=201)


@login_required(login_url='/giris/')
@check_timeout
@require_POST
def ogunleri_kopyala(request):
    """Bir onceki gunun ogunlerini secili bos gune kopyalar."""
    hedef_tarih = _parse_tarih(request.POST.get('tarih'))
    if hedef_tarih > timezone.localdate():
        return JsonResponse({'error': 'Gelecek gunlere ogun kopyalanamaz.'}, status=400)

    kaynak_tarih = hedef_tarih - timedelta(days=1)
    kaynaklar = list(OgunKaydi.objects.filter(user=request.user, tarih=kaynak_tarih).order_by('id'))
    if not kaynaklar:
        return JsonResponse({'error': 'Kopyalanacak onceki gun ogunu bulunamadi.'}, status=400)
    if OgunKaydi.objects.filter(user=request.user, tarih=hedef_tarih).exists():
        return JsonResponse({'error': 'Bu gunde zaten ogun kaydi var.'}, status=400)

    with transaction.atomic():
        OgunKaydi.objects.bulk_create([
            OgunKaydi(
                user=request.user,
                tarih=hedef_tarih,
                ogun_tipi=k.ogun_tipi,
                besin=k.besin,
                porsiyon=k.porsiyon,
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

    data = _gun_verisi(request.user, hedef_tarih)
    data['kopyalanan'] = len(kaynaklar)
    return JsonResponse(data, status=201)


@login_required(login_url='/giris/')
@check_timeout
@require_POST
def ogun_ekle(request):
    """Secili gune/ogune yeni besin kaydi ekler.

    besin_id verilirse makrolar sunucuda besin.x_100g uzerinden hesaplanir
    (istemci makro gonderse de sunucu yetkilidir). Aksi halde custom besindir:
    besin_isim + makrolar payload'dan alinir.
    """
    data = request.POST
    tarih = _parse_tarih(data.get('tarih'))
    if tarih > timezone.localdate():
        return JsonResponse({'error': 'Gelecek tarihe kayit eklenemez.'}, status=400)
    ogun_tipi = data.get('ogun_tipi')
    if ogun_tipi not in OGUN_TIPLERI:
        return JsonResponse({'error': 'Gecersiz ogun tipi.'}, status=400)

    try:
        miktar = _parse_decimal(data.get('miktar'), 'Miktar')
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    if miktar <= 0 or miktar > _MAX_MIKTAR:
        return JsonResponse({'error': 'Miktar 0 ile 10000 arasinda olmali.'}, status=400)

    besin_id = data.get('besin_id')
    porsiyon_id = data.get('porsiyon_id')
    besin = None
    porsiyon = None
    miktar_birimi = 'g'

    if besin_id not in (None, ''):
        besin = get_object_or_404(Besin, pk=besin_id)
        besin_isim = besin.isim

        if porsiyon_id not in (None, ''):
            porsiyon = get_object_or_404(BesinPorsiyon, pk=porsiyon_id, besin=besin)
            gram_agirlik = miktar * porsiyon.gram_esdegeri
            miktar_birimi = porsiyon.isim
        else:
            gram_agirlik = miktar

        # Gram tavani porsiyon carpimindan SONRA kontrol edilir; yukaridaki
        # _MAX_MIKTAR kontrolu yalniz ham sayiya bakiyor ve 15 kg'lik bir
        # kaydi durduramiyordu.
        hata = _gram_hatasi(gram_agirlik)
        if hata:
            return JsonResponse({'error': hata}, status=400)

        kalori = int((Decimal(besin.kalori_100g) * gram_agirlik) / Decimal('100'))
        protein = _clamp_makro((besin.protein_100g * gram_agirlik) / Decimal('100'))
        karbonhidrat = _clamp_makro((besin.karbonhidrat_100g * gram_agirlik) / Decimal('100'))
        yag = _clamp_makro((besin.yag_100g * gram_agirlik) / Decimal('100'))
    else:
        besin_isim = (data.get('besin_isim') or '').strip()
        if not besin_isim:
            return JsonResponse({'error': 'Besin ismi bos birakilamaz.'}, status=400)
        # Ozel besinde birim her zaman gram, yani miktarin kendisi agirliktir.
        hata = _gram_hatasi(miktar)
        if hata:
            return JsonResponse({'error': hata}, status=400)
        try:
            kalori = int(data.get('kalori') or 0)
            protein = _parse_decimal(data.get('protein') or 0, 'Protein')
            karbonhidrat = _parse_decimal(data.get('karbonhidrat') or 0, 'Karbonhidrat')
            yag = _parse_decimal(data.get('yag') or 0, 'Yag')
        except (ValueError, TypeError):
            return JsonResponse({'error': 'Makro degerleri gecerli sayi olmali.'}, status=400)
        # Burada degerleri kullanici yaziyor: sessizce kirpmak yerine soyle.
        hata = _makro_hatasi(protein, karbonhidrat, yag)
        if hata:
            return JsonResponse({'error': hata}, status=400)

    kalori = max(0, min(kalori, _MAX_KALORI))

    with transaction.atomic():
        OgunKaydi.objects.create(
            user=request.user,
            tarih=tarih,
            ogun_tipi=ogun_tipi,
            besin=besin,
            porsiyon=porsiyon,
            besin_isim=besin_isim[:150],
            miktar=miktar,
            miktar_birimi=miktar_birimi,
            kalori=kalori,
            protein=protein,
            karbonhidrat=karbonhidrat,
            yag=yag,
        )
        _gunluk_toplami_guncelle(request.user, tarih)

    return JsonResponse(_gun_verisi(request.user, tarih), status=201)


@login_required(login_url='/giris/')
@check_timeout
@require_POST
def ogun_guncelle(request, pk):
    """Bir ogun kaydinin miktarini (ve porsiyonunu) gunceller; makrolar yeniden hesaplanir.

    Ekle modaliyla parite icin porsiyon degisimini de destekler: istemci
    `porsiyon_id` gonderirse birim degisir (API OgunGuncelle ile ayni).
    `porsiyon_id='g'` veya bos ise gram moduna gecilir.
    """
    kayit = get_object_or_404(OgunKaydi.objects.select_related('besin', 'porsiyon'), pk=pk, user=request.user)
    try:
        yeni_miktar = _parse_decimal(request.POST.get('miktar'), 'Miktar')
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    if yeni_miktar <= 0 or yeni_miktar > _MAX_MIKTAR:
        return JsonResponse({'error': 'Miktar 0 ile 10000 arasinda olmali.'}, status=400)

    tarih = kayit.tarih
    if kayit.besin_id is not None:
        besin = kayit.besin
        # Porsiyon degisimi destegi (ekle modaliyla parite).
        if 'porsiyon_id' in request.POST:
            porsiyon_raw = request.POST.get('porsiyon_id')
            if porsiyon_raw in (None, '', 'g'):
                porsiyon = None
                miktar_birimi = 'g'
                gram_agirlik = yeni_miktar
            else:
                porsiyon = get_object_or_404(BesinPorsiyon, pk=porsiyon_raw, besin=besin)
                miktar_birimi = porsiyon.isim
                gram_agirlik = yeni_miktar * porsiyon.gram_esdegeri
        else:
            # porsiyon_id gonderilmediyse mevcut birimi koru (geri uyumluluk).
            if kayit.porsiyon_id is not None and kayit.porsiyon is not None:
                porsiyon = kayit.porsiyon
                miktar_birimi = porsiyon.isim
                gram_agirlik = yeni_miktar * porsiyon.gram_esdegeri
            else:
                porsiyon = None
                miktar_birimi = kayit.miktar_birimi or 'g'
                gram_agirlik = yeni_miktar

        hata = _gram_hatasi(gram_agirlik)
        if hata:
            return JsonResponse({'error': hata}, status=400)

        kayit.kalori = int((Decimal(besin.kalori_100g) * gram_agirlik) / Decimal('100'))
        kayit.protein = _clamp_makro((besin.protein_100g * gram_agirlik) / Decimal('100'))
        kayit.karbonhidrat = _clamp_makro((besin.karbonhidrat_100g * gram_agirlik) / Decimal('100'))
        kayit.yag = _clamp_makro((besin.yag_100g * gram_agirlik) / Decimal('100'))
        kayit.porsiyon = porsiyon
        kayit.miktar_birimi = miktar_birimi
    else:
        # Ozel besinde birim gramdir; miktarin kendisi agirlik demektir.
        hata = _gram_hatasi(yeni_miktar)
        if hata:
            return JsonResponse({'error': hata}, status=400)

        # Custom besin: eski deger * (yeni/eski) ile orantili olcekle.
        oran = (yeni_miktar / kayit.miktar) if kayit.miktar else Decimal('1')
        yeni_protein = kayit.protein * oran
        yeni_karbonhidrat = kayit.karbonhidrat * oran
        yeni_yag = kayit.yag * oran
        # Olcekleme sonucu tavani asabilir (kucuk miktarli, yuksek makrolu bir
        # kayit buyutulurse). Sessizce kirpmak yerine kullaniciya soyle.
        hata = _makro_hatasi(yeni_protein, yeni_karbonhidrat, yeni_yag)
        if hata:
            return JsonResponse({'error': hata}, status=400)

        kayit.kalori = int(Decimal(kayit.kalori) * oran)
        kayit.protein = yeni_protein
        kayit.karbonhidrat = yeni_karbonhidrat
        kayit.yag = yeni_yag

    kayit.kalori = max(0, min(kayit.kalori, _MAX_KALORI))
    kayit.miktar = yeni_miktar

    with transaction.atomic():
        kayit.save(update_fields=['miktar', 'porsiyon', 'miktar_birimi', 'kalori', 'protein', 'karbonhidrat', 'yag'])
        _gunluk_toplami_guncelle(request.user, tarih)

    return JsonResponse(_gun_verisi(request.user, tarih))


@login_required(login_url='/giris/')
@check_timeout
@require_POST
def ogun_sil(request, pk):
    """Bir ogun kaydini siler ve gunluk toplami gunceller."""
    kayit = get_object_or_404(OgunKaydi, pk=pk, user=request.user)
    tarih = kayit.tarih
    with transaction.atomic():
        kayit.delete()
        _gunluk_toplami_guncelle(request.user, tarih)
    return JsonResponse(_gun_verisi(request.user, tarih))


@login_required(login_url='/giris/')
@check_timeout
@require_POST
def su_ekle(request):
    """Secili gune su ekler/cikarir (clamp 0..100000 ml)."""
    tarih = _parse_tarih(request.POST.get('tarih'))
    if tarih > timezone.localdate():
        return JsonResponse({'error': 'Gelecek tarihe kayit eklenemez.'}, status=400)
    try:
        ml = int(request.POST.get('ml'))
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Gecersiz su miktari.'}, status=400)

    with transaction.atomic():
        gun, _ = GunlukBeslenmeSu.objects.select_for_update().get_or_create(
            user=request.user, tarih=tarih,
        )
        gun.su_ml = max(0, min(gun.su_ml + ml, 100000))
        gun.save(update_fields=['su_ml'])

    return JsonResponse(_gun_verisi(request.user, tarih))
