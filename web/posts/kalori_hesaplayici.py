"""Kalori hesaplama aracinin tum formulleri (tek dogruluk kaynagi).

fitrehber.com.tr/kalori-hesaplama/ sayfasi bu modulu cagirir. Formuller SADECE
burada yasar; frontend JS hesaplamayi sunucudan fetch ile alir, boylece JS<->Python
formul kopyasi (drift riski) olmaz. Testler bu fonksiyonlari kilitler.

Yontemler:
  - BMR: Mifflin-St Jeor (varsayilan, en dogru kabul edilen) ve Katch-McArdle
    (yagsiz kutleden; yag orani bilinince daha dogru -> Detayli mod).
  - TDEE: BMR x aktivite carpani.
  - Yag orani: US Navy cevre-olcum yontemi (Detayli) ve BMI tabanli Deurenberg
    (Basit, "yaklasik").
  - VKI, ideal kilo araligi, su ihtiyaci, hedefe gore kalori tablosu, makro dagilimi.
"""
import math

# --- Sabitler ---------------------------------------------------------------

# (carpan, etiket) — TDEE hesabinda kullanilir.
AKTIVITE_SECENEKLERI = {
    'sedanter':   (1.2,   'Hareketsiz (masa başı, az/hiç egzersiz)'),
    'hafif':      (1.375, 'Hafif aktif (haftada 1-3 gün egzersiz)'),
    'orta':       (1.55,  'Orta aktif (haftada 3-5 gün egzersiz)'),
    'aktif':      (1.725, 'Çok aktif (haftada 6-7 gün egzersiz)'),
    'cok_aktif':  (1.9,   'Aşırı aktif (ağır iş / günde 2 antrenman)'),
}

# (protein%, karbonhidrat%, yag%, etiket)
MAKRO_ORANLARI = {
    'dengeli':        (0.30, 0.45, 0.25, 'Dengeli'),
    'yuksek_protein': (0.40, 0.35, 0.25, 'Yüksek Protein'),
    'dusuk_karb':     (0.40, 0.20, 0.40, 'Düşük Karbonhidrat'),
}

# (anahtar, etiket, gunluk_kalori_farki, haftalik_kilo_degisimi)
HEDEFLER = (
    ('hizli_ver',  'Hızlı Kilo Ver',  -750, -0.75),
    ('ver',        'Kilo Ver',        -500, -0.50),
    ('hafif_ver',  'Hafif Kilo Ver',  -250, -0.25),
    ('koru',       'Kilonu Koru',         0,  0.00),
    ('hafif_al',   'Hafif Kilo Al',    250,  0.25),
    ('al',         'Kilo Al',          500,  0.50),
)

# Saglikli minimum gunluk kalori tabani (asiri acigi engeller).
KALORI_TABANI = {'E': 1500, 'K': 1200, 'B': 1350}

# Girdi makul araliklari (clamp + dogrulama icin).
ARALIK = {
    'yas':   (15, 100),
    'boy':   (100, 250),   # cm
    'kilo':  (30, 400),    # kg
    'boyun': (20, 80),     # cm
    'bel':   (40, 200),    # cm
    'kalca': (50, 200),    # cm
}


class GirdiHatasi(ValueError):
    """Kullaniciya gosterilecek dogrulama hatasi."""


# --- Yardimcilar ------------------------------------------------------------

def _clamp(value, low, high):
    return max(low, min(high, value))


def _sayi(raw, alan, zorunlu=True):
    """Metni float'a cevirir (virgullu giris kabul); hatada GirdiHatasi."""
    if raw is None or str(raw).strip() == '':
        if zorunlu:
            raise GirdiHatasi(f'{alan} alani zorunludur.')
        return None
    try:
        deger = float(str(raw).replace(',', '.'))
    except (TypeError, ValueError):
        raise GirdiHatasi(f'{alan} gecerli bir sayi olmalidir.')
    # nan/inf float'a donusur ama karsilastirmalari sessizce gecip int(nan) ile
    # ileride ValueError firlatir (500). Burada kullanici hatasi olarak yakala.
    if not math.isfinite(deger):
        raise GirdiHatasi(f'{alan} gecerli bir sayi olmalidir.')
    return deger


def _aralikta(deger, anahtar, alan):
    """Degeri ARALIK[anahtar] sinirlari icinde dogrular; disindaysa GirdiHatasi."""
    lo, hi = ARALIK[anahtar]
    if deger < lo or deger > hi:
        raise GirdiHatasi(f'{alan} {lo}-{hi} araliginda olmalidir.')
    return deger


def _normalize_cinsiyet(raw):
    c = (str(raw or '').strip().upper())[:1]
    return c if c in ('E', 'K') else 'B'


# --- Temel hesaplar ---------------------------------------------------------

def bmr_mifflin(cinsiyet, kilo, boy, yas):
    """Mifflin-St Jeor BMR (kcal/gun). cinsiyet: 'E'/'K'/'B' (B=ortalama)."""
    taban = (10 * kilo) + (6.25 * boy) - (5 * yas)
    if cinsiyet == 'E':
        return taban + 5
    if cinsiyet == 'K':
        return taban - 161
    return taban + (5 - 161) / 2  # bilinmeyen -> iki formulun ortalamasi


def yagsiz_kutle(kilo, yag_orani):
    """Yagsiz vucut kutlesi (kg)."""
    return kilo * (1 - yag_orani / 100.0)


def bmr_katch(kilo, yag_orani):
    """Katch-McArdle BMR (kcal/gun) — yagsiz kutleye dayanir."""
    return 370 + 21.6 * yagsiz_kutle(kilo, yag_orani)


def tdee(bmr, aktivite):
    carpan = AKTIVITE_SECENEKLERI.get(aktivite, AKTIVITE_SECENEKLERI['sedanter'])[0]
    return bmr * carpan


def vki(kilo, boy_cm):
    m = boy_cm / 100.0
    return kilo / (m * m)


def vki_kategori(deger):
    if deger < 18.5:
        return 'Zayif'
    if deger < 25:
        return 'Normal'
    if deger < 30:
        return 'Fazla Kilolu'
    if deger < 35:
        return 'Obez (1. Derece)'
    if deger < 40:
        return 'Obez (2. Derece)'
    return 'Asiri Obez (3. Derece)'


def yag_orani_navy(cinsiyet, boy, boyun, bel, kalca=None):
    """US Navy cevre-olcum yontemi (cm girisli). Sonuc %; [3,60] araligina clamp.

    Bel/kalca olcumleri boyundan buyuk olmali (log10 pozitif olmali).
    """
    if cinsiyet == 'K':
        if kalca is None:
            raise GirdiHatasi('Kadinlar icin kalca olcusu zorunludur.')
        ic = bel + kalca - boyun
        if ic <= 0:
            raise GirdiHatasi('Bel + kalca olcusu, boyun olcusunden buyuk olmalidir.')
        yuzde = 495 / (1.29579 - 0.35004 * math.log10(ic)
                       + 0.22100 * math.log10(boy)) - 450
    else:
        ic = bel - boyun
        if ic <= 0:
            raise GirdiHatasi('Bel olcusu, boyun olcusunden buyuk olmalidir.')
        yuzde = 495 / (1.0324 - 0.19077 * math.log10(ic)
                       + 0.15456 * math.log10(boy)) - 450
    return round(_clamp(yuzde, 3.0, 60.0), 1)


def yag_orani_bmi(vki_deger, yas, cinsiyet):
    """Deurenberg (BMI tabanli) yag orani tahmini. Yaklasiktir."""
    cinsiyet_kat = 1 if cinsiyet == 'E' else (0 if cinsiyet == 'K' else 0.5)
    yuzde = 1.20 * vki_deger + 0.23 * yas - 10.8 * cinsiyet_kat - 5.4
    return round(_clamp(yuzde, 3.0, 60.0), 1)


def yag_kategori(yag, cinsiyet):
    """Vucut yag orani kategorisi (ACE benzeri bantlar)."""
    if cinsiyet == 'K':
        bantlar = ((14, 'Esansiyel'), (21, 'Atletik'), (25, 'Fitness'),
                   (32, 'Ortalama'), (float('inf'), 'Yuksek'))
    else:
        bantlar = ((6, 'Esansiyel'), (14, 'Atletik'), (18, 'Fitness'),
                   (25, 'Ortalama'), (float('inf'), 'Yuksek'))
    for ust, ad in bantlar:
        if yag < ust:
            return ad
    return 'Yuksek'


def ideal_kilo_araligi(boy_cm):
    """Saglikli VKI (18.5-24.9) araligina denk gelen kilo araligi (kg)."""
    m = boy_cm / 100.0
    return round(18.5 * m * m, 1), round(24.9 * m * m, 1)


def su_ihtiyaci(kilo):
    """Gunluk su ihtiyaci (ml) ~ kilo x 35."""
    return int(_clamp(round(kilo * 35), 1500, 5000))


def makrolar(kalori, oran='dengeli'):
    """Verilen kaloriyi makro gramlarina dagitir (P,K /4; Y /9)."""
    p, k, y, _ = MAKRO_ORANLARI.get(oran, MAKRO_ORANLARI['dengeli'])
    return {
        'protein': int(round(kalori * p / 4)),
        'karbonhidrat': int(round(kalori * k / 4)),
        'yag': int(round(kalori * y / 9)),
    }


def hedef_tablosu(tdee_deger, cinsiyet, makro_oran='dengeli'):
    """Her hedef icin kalori + makro satiri uretir; saglikli tabana clamp."""
    taban = KALORI_TABANI.get(cinsiyet, KALORI_TABANI['B'])
    satirlar = []
    for anahtar, etiket, fark, haftalik in HEDEFLER:
        kalori = int(round(tdee_deger)) + fark
        if fark < 0:
            kalori = max(kalori, taban)  # asiri acigi engelle
        satir = {
            'anahtar': anahtar,
            'etiket': etiket,
            'kalori': kalori,
            'fark': fark,
            'haftalik_kg': haftalik,
            # Her preset icin makro gramlari (frontend hedef/makro gecisini sunucuya
            # gitmeden, tek dogruluk kaynagindan hesaplanmis veriyle yapsin diye).
            'makro_presetler': {oran: makrolar(kalori, oran) for oran in MAKRO_ORANLARI},
        }
        satir.update(makrolar(kalori, makro_oran))
        satirlar.append(satir)
    return satirlar


# --- Orkestrator ------------------------------------------------------------

def hesapla(mod='basit', **p):
    """Tum sonucu (dict) uretir. Girdi parse + dogrulama burada yapilir.

    Beklenen p anahtarlari: cinsiyet, yas, boy, kilo, aktivite, makro_oran,
    (detayli icin) boyun, bel, kalca. Hatada GirdiHatasi firlatir.
    """
    cinsiyet = _normalize_cinsiyet(p.get('cinsiyet'))
    yas = int(_aralikta(_sayi(p.get('yas'), 'Yas'), 'yas', 'Yas'))
    boy = _aralikta(_sayi(p.get('boy'), 'Boy'), 'boy', 'Boy')
    kilo = _aralikta(_sayi(p.get('kilo'), 'Kilo'), 'kilo', 'Kilo')
    aktivite = p.get('aktivite') if p.get('aktivite') in AKTIVITE_SECENEKLERI else 'sedanter'
    makro_oran = p.get('makro_oran') if p.get('makro_oran') in MAKRO_ORANLARI else 'dengeli'
    detayli = (mod == 'detayli')

    vki_deger = round(vki(kilo, boy), 1)
    yag_bmi = yag_orani_bmi(vki_deger, yas, cinsiyet)

    yag_navy = None
    yagsiz = yag_kutlesi = None
    if detayli:
        boyun = _aralikta(_sayi(p.get('boyun'), 'Boyun olcusu'), 'boyun', 'Boyun olcusu')
        bel = _aralikta(_sayi(p.get('bel'), 'Bel olcusu'), 'bel', 'Bel olcusu')
        kalca = None
        if cinsiyet == 'K':
            kalca = _aralikta(_sayi(p.get('kalca'), 'Kalca olcusu'), 'kalca', 'Kalca olcusu')
        yag_navy = yag_orani_navy(cinsiyet, boy, boyun, bel, kalca)
        yagsiz = round(yagsiz_kutle(kilo, yag_navy), 1)
        yag_kutlesi = round(kilo - yagsiz, 1)

    # Yag orani biliniyorsa (Detayli/Navy) Katch-McArdle, yoksa Mifflin.
    yag_orani = yag_navy if yag_navy is not None else yag_bmi
    bmr_m = bmr_mifflin(cinsiyet, kilo, boy, yas)
    if detayli:
        bmr = bmr_katch(kilo, yag_navy)
        bmr_yontem = 'Katch-McArdle'
    else:
        bmr = bmr_m
        bmr_yontem = 'Mifflin-St Jeor'

    tdee_deger = tdee(bmr, aktivite)
    ideal_min, ideal_max = ideal_kilo_araligi(boy)
    hedefler = hedef_tablosu(tdee_deger, cinsiyet, makro_oran)
    varsayilan_hedef = next(h for h in hedefler if h['anahtar'] == 'koru')

    return {
        'mod': 'detayli' if detayli else 'basit',
        'cinsiyet': cinsiyet,
        'yas': yas,
        'boy': round(boy, 1),
        'kilo': round(kilo, 1),
        'aktivite': aktivite,
        'aktivite_label': AKTIVITE_SECENEKLERI[aktivite][1],
        'makro_oran': makro_oran,
        'makro_oran_label': MAKRO_ORANLARI[makro_oran][3],
        'bmr': int(round(bmr)),
        'bmr_yontem': bmr_yontem,
        'bmr_mifflin': int(round(bmr_m)),
        'tdee': int(round(tdee_deger)),
        'vki': vki_deger,
        'vki_kategori': vki_kategori(vki_deger),
        'yag_orani': yag_orani,
        'yag_orani_yontem': 'US Navy' if yag_navy is not None else 'BMI (Deurenberg)',
        'yag_orani_bmi': yag_bmi,
        'yag_kategori': yag_kategori(yag_orani, cinsiyet),
        'yagsiz_kutle': yagsiz,
        'yag_kutlesi': yag_kutlesi,
        'ideal_kilo_min': ideal_min,
        'ideal_kilo_max': ideal_max,
        'su_ml': su_ihtiyaci(kilo),
        'hedefler': hedefler,
        'varsayilan_hedef': varsayilan_hedef,
        'makro_secenekleri': [
            {'anahtar': k, 'etiket': v[3]} for k, v in MAKRO_ORANLARI.items()
        ],
    }
