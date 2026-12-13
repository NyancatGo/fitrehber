"""Beslenme hedeflerini (kalori/makro/su) profilden hesaplar.

Mobil uygulamadaki `lib/shared/utils/beslenme_hesaplayici.dart` mantiginin
birebir Python karsiligidir; web ile mobil ayni hedefleri uretsin diye formuller
tek yerde tutulur. Mifflin-St Jeor BMR + sabit aktivite carpani (1.375) +
hedefe gore +/-300 kcal duzeltmesi kullanir.
"""
from django.utils import timezone

# Profil verisi eksik/yetersizse gosterilecek guvenli varsayilan hedefler.
VARSAYILAN_HEDEFLER = {
    'kalori': 2000,
    'protein': 150.0,
    'karbonhidrat': 250.0,
    'yag': 65.0,
    'su': 2500,
}


def _clamp(value, low, high):
    return max(low, min(high, value))


def _hesapla_yas(dogum_tarihi):
    """Dogum tarihinden yasi hesaplar; yoksa makul yetiskin varsayimi (25)."""
    if not dogum_tarihi:
        return 25
    bugun = timezone.localdate()
    yas = bugun.year - dogum_tarihi.year
    if (bugun.month, bugun.day) < (dogum_tarihi.month, dogum_tarihi.day):
        yas -= 1
    return int(_clamp(yas, 10, 100))


def beslenme_hedefleri(profil):
    """Profilden gunluk kalori/makro/su hedeflerini dondurur.

    Donen dict: {'kalori': int, 'protein': float, 'karbonhidrat': float,
                 'yag': float, 'su': int}
    Boy/kilo yoksa VARSAYILAN_HEDEFLER doner.
    """
    if profil is None:
        return dict(VARSAYILAN_HEDEFLER)

    kilo = float(profil.kilo) if profil.kilo else None
    boy = float(profil.boy) if profil.boy else None
    cinsiyet = (profil.cinsiyet or '').upper()

    # Boy/kilo olmadan BMR guvenilir olmaz -> varsayilan hedef goster.
    if not kilo or not boy or kilo <= 0 or boy <= 0:
        return dict(VARSAYILAN_HEDEFLER)

    yas = _hesapla_yas(profil.dogum_tarihi)

    # Mifflin-St Jeor BMR: erkek +5, kadin -161; bos/bilinmeyen -> ortalama.
    if cinsiyet == 'E':
        bmr = (10 * kilo) + (6.25 * boy) - (5 * yas) + 5
    elif cinsiyet == 'K':
        bmr = (10 * kilo) + (6.25 * boy) - (5 * yas) - 161
    else:
        bmr_e = (10 * kilo) + (6.25 * boy) - (5 * yas) + 5
        bmr_k = (10 * kilo) + (6.25 * boy) - (5 * yas) - 161
        bmr = (bmr_e + bmr_k) / 2

    # Uygulama aktivite seviyesi sormadigi icin orta seviye carpan sabit.
    tdee = bmr * 1.375

    hedef = (profil.fitness_hedefi or '').lower()
    if any(k in hedef for k in (
        'zayıfla', 'zayifla', 'kilo ver', 'cut', 'lose',
        'yağ kayb', 'yag kayb', 'fat loss',
    )):
        tdee -= 300
    elif any(k in hedef for k in ('kas', 'kilo al', 'bulk', 'gain')):
        tdee += 300
    # "Kondisyon / genel saglik" koruma hedefidir; TDEE aynen kalir.

    kalori = int(_clamp(round(tdee), 1200, 5000))

    # Makro dagilimi sabit: protein %30, karbonhidrat %45, yag %25.
    protein_g = (kalori * 0.30) / 4
    karb_g = (kalori * 0.45) / 4
    yag_g = (kalori * 0.25) / 9

    # Kullanici manuel su hedefi verdiyse o kazanir; yoksa kilo x 35 ml.
    custom_su = profil.gunluk_su_hedefi_ml
    if custom_su and custom_su > 0:
        su_ml = int(_clamp(custom_su, 500, 10000))
    else:
        su_ml = int(_clamp(round(kilo * 35), 1500, 5000))

    return {
        'kalori': kalori,
        'protein': round(protein_g, 1),
        'karbonhidrat': round(karb_g, 1),
        'yag': round(yag_g, 1),
        'su': su_ml,
    }
