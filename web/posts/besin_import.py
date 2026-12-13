"""Besin import/senkron cekirdegi (tek dogruluk kaynagi).

Hem data migration (apps.get_model ile historical model) hem de
`import_besinler` management command (gercek Besin modeli) ayni kodu kullanir;
model sinifi parametre olarak gecilir (dependency injection), boylece migration
ile komut arasinda mantik kopyasi/drift olmaz.

Eslestirme onceligi (idempotent upsert):
  1) kaynak_id   -> JSON `id` (en stabil capraz-sistem anahtari; mobil senkronda
                   yerel kayit bu degerle sunucu kaydina baglanir).
  2) barkod      -> markali urunlerde JSON id zaten barkoddur.
  3) normalize isim -> YALNIZ kaynak_id'siz mevcut satirlar + JSON kaydi barkodsuz
                   (jenerik) ise. Bu, 0028'in `isim` ile ekledigi 656 jenerik
                   besine kaynak_id + mikrobesin backfill'i yapar. Markali kayit
                   asla isimle eslesmez (jenerik bir satiri ele gecirmesin diye).

updated_at her degisen/yeni satirda otomatik guncellenir (auto_now); degismeyen
satirlara dokunulmaz, boylece mobil `?since=` delta senkronu minimal kalir.
"""
import json
import os
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

_MAX_MAKRO = Decimal('9999.9')      # protein/karbonhidrat/yag: max_digits=5
_MAX_MIKRO = Decimal('999999.9')    # mikrobesinler: max_digits=7
_MAX_KALORI = 2147483647

# Import edilen kanonik veri dosyalari. Sira onemli degil; her dosya kendi
# source_type'i ile isaretlenir (bkz. load_food_records).
#   foods_cleaned.json      -> cig/genel malzemeler (curated seed)
#   foods_brands_tr.json    -> TR markali paketli urunler (OpenFoodFacts)
#   foods_ev_yemekleri.json -> pismis Turk ev yemekleri (TurKomp/USDA capraz
#                              dogrulamali curated set; malzeme degil YEMEK)
DATA_FILES = (
    'foods_cleaned.json',
    'foods_brands_tr.json',
    'foods_ev_yemekleri.json',
)

# Mevcut satir ile JSON kaydini karsilastirirken bakilan alanlar (degisiklik
# tespiti). updated_at burada YOK; yalniz icerik degisince auto_now tetiklenir.
_COMPARE_FIELDS = (
    'isim', 'isim_ingilizce', 'marka', 'barkod', 'kaynak_id',
    'kalori_100g', 'protein_100g', 'karbonhidrat_100g', 'yag_100g',
    'sodyum_100g', 'potasyum_100g', 'kolesterol_100g',
    'lif_100g', 'seker_100g', 'doymus_yag_100g', 'is_verified',
    'source_type',
)


def _dec(value, max_value):
    """JSON sayisini 1 ondalikli, negatif olmayan, alanin sigdiracagi Decimal'e cevirir."""
    try:
        d = Decimal(str(value if value is not None else 0)).quantize(
            Decimal('0.1'), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError):
        return Decimal('0.0')
    if not d.is_finite() or d < 0:
        return Decimal('0.0')
    return d if d <= max_value else max_value


def _dec_nullable(value, max_value):
    """Mikrobesinler icin: JSON'da null ise NULL dondurur, 0 degil.

    Fark anlamlidir: NULL "bu deger olculmedi/bilinmiyor", 0 ise "bu besin bu
    ogeden hic icermiyor" demek. Eskiden _dec kullaniliyordu ve null gelen her
    mikrobesin 0 olarak yaziliyordu; sonucta veritabani olcmedigi degerler icin
    sifir IDDIA ediyordu (orn. Imam Bayildi sodyum = 0 mg, tuzlu bir yemek icin
    yanlis). Model bu alanlarda null=True tanimliyor, yani sema zaten dogru
    davranisi bekliyordu.

    Makrolar (protein/karbonhidrat/yag) bu fonksiyonu KULLANMAZ; onlar zorunlu
    ve modelde null kabul etmiyor.
    """
    if value is None:
        return None
    return _dec(value, max_value)


def _kalori(value):
    try:
        k = int(round(float(value or 0)))
    except (TypeError, ValueError):
        return 0
    return max(0, min(k, _MAX_KALORI))


def _is_barcode(raw):
    return bool(raw) and raw.isdigit() and 8 <= len(raw) <= 14


def _norm_isim(s):
    return (s or '').strip().lower()


def parse_food(raw):
    """Tek JSON kaydini normalize edilmis alan dict'ine cevirir; gecersizse None."""
    kaynak_id = str(raw.get('id') or '').strip()
    isim = str(raw.get('isim') or '').strip()
    if not kaynak_id or not isim:
        return None
    kalori = _kalori(raw.get('kalori100g'))
    if kalori <= 0:
        return None  # kalorisiz kayit arama/ogun icin anlamsiz (mobil de >0 filtreler)
    marka = str(raw.get('brand') or '').strip()
    return {
        'kaynak_id': kaynak_id[:64],
        'isim': isim[:150],
        'isim_ingilizce': str(raw.get('isim_ingilizce') or '').strip()[:120],
        'marka': (marka[:100] or None),
        'barkod': kaynak_id if _is_barcode(kaynak_id) else None,
        'kalori_100g': kalori,
        'protein_100g': _dec(raw.get('protein100g'), _MAX_MAKRO),
        'karbonhidrat_100g': _dec(raw.get('karbonhidrat100g'), _MAX_MAKRO),
        'yag_100g': _dec(raw.get('yag100g'), _MAX_MAKRO),
        # Mikrobesinler nullable: olculmemis deger 0 olarak YAZILMAZ (bkz. _dec_nullable).
        'sodyum_100g': _dec_nullable(raw.get('sodyum100g'), _MAX_MIKRO),
        'potasyum_100g': _dec_nullable(raw.get('potasyum100g'), _MAX_MIKRO),
        'kolesterol_100g': _dec_nullable(raw.get('kolesterol100g'), _MAX_MIKRO),
        'lif_100g': _dec_nullable(raw.get('lif100g'), _MAX_MIKRO),
        'seker_100g': _dec_nullable(raw.get('seker100g'), _MAX_MIKRO),
        'doymus_yag_100g': _dec_nullable(raw.get('doymus_yag100g'), _MAX_MIKRO),
        'is_verified': bool(raw.get('isVerified', False)),
        # Veri dosyasindaki elle yazilmis eşanlamlilar. Model alani DEGIL;
        # _record_for_model bunu otomatik eler, import_foods ayrica isler.
        'curated_aliases': _stringler(raw.get('_aliaslar')),
    }


def load_food_records(data_dir):
    """data_dir altindaki JSON dosyalarini okuyup gecerli kayitlari dondurur."""
    records = []
    for fname in DATA_FILES:
        path = os.path.join(data_dir, fname)
        if not os.path.exists(path):
            continue
        source_type = 'openfoodfacts' if fname == 'foods_brands_tr.json' else 'seed'
        with open(path, encoding='utf-8') as fh:
            for raw in json.load(fh):
                parsed = parse_food(raw)
                if parsed:
                    parsed['source_type'] = source_type
                    records.append(parsed)
    return records


def _model_field_names(Model):
    return {field.name for field in Model._meta.fields}


def _record_for_model(record, Model):
    fields = _model_field_names(Model)
    return {key: value for key, value in record.items() if key in fields}


def _stringler(raw):
    """JSON listesini temiz string listesine cevirir; liste degilse bos doner."""
    if not isinstance(raw, list):
        return []
    temiz = []
    for item in raw:
        metin = str(item or '').strip()
        if metin and metin not in temiz:
            temiz.append(metin[:160])
    return temiz


def curated_aliaslari_uygula(besin, aliaslar, BesinAliasModel):
    """Veri dosyasindaki `_aliaslar` degerlerini BesinAlias'a yazar.

    `sync_aliases_for_food` besinin ADINDAN turetilebilen varyantlari uretiyor
    (ASCII katlamasi, marka kombinasyonlari, yazim hatasi haritasi). Ama veri
    dosyasinda elle yazilmis eşanlamlilari GORMUYOR — "Ali Nazik" icin
    "alinazik", "Kuymak" icin "mihlama" gibi. Bu yuzden curated alias'larin
    %73'u sessizce kayboluyordu.

    Mevcut alias'i silmez; yalniz eksikleri ekler. Kaynak 'curated' olarak
    isaretlenir ki otomatik uretilenlerden ayirt edilebilsin.
    """
    if not aliaslar:
        return False
    from .besin_quality import normalize_food_text

    degisti = False
    for isim in aliaslar:
        normalized = normalize_food_text(isim)
        if not normalized:
            continue
        _, created = BesinAliasModel.objects.get_or_create(
            besin=besin,
            normalized=normalized,
            defaults={'isim': isim, 'source': 'curated'},
        )
        if created:
            degisti = True
    return degisti


def _chunks(values, size=900):
    values = list(values)
    for index in range(0, len(values), size):
        yield values[index:index + size]


def _fetch_existing_by_field(Model, field_name, values):
    if not values:
        return []

    found = []
    lookup = f'{field_name}__in'
    for chunk in _chunks(values):
        found.extend(Model.objects.filter(**{lookup: chunk}))
    return found


def sync_aliases_for_food(b, BesinAliasModel):
    """Create/update automatic aliases for a food without deleting manual aliases.

    Generates aliases from multiple sources:
    1. Original isim and isim_ingilizce (as before)
    2. Turkish character stripped variants (ı→i, ö→o, ü→u, ş→s, ç→c, ğ→g)
    3. Brand + name and name + brand combinations
    4. Common Turkish food typo/variant mappings
    """
    from .besin_quality import normalize_food_text

    # --- Yaygın Türkçe gıda yazım varyasyonları ---
    _TYPO_MAP = {
        'yoğurt': ['yogurt', 'yoghurt'],
        'süt': ['sut'],
        'peynir': ['peynır'],
        'çörek': ['corek'],
        'şeker': ['seker'],
        'börek': ['borek'],
        'köfte': ['kofte'],
        'pilav': ['pilaw'],
        'makarna': ['pasta'],
        'tavuk': ['chicken'],
        'biftek': ['steak', 'beefsteak'],
        'yumurta': ['egg'],
        'ekmek': ['bread'],
        'tereyağı': ['tereyagi', 'butter'],
        'zeytinyağı': ['zeytinyagi', 'olive oil'],
        'bal': ['honey'],
        'ceviz': ['walnut'],
        'badem': ['almond'],
        'fındık': ['findik', 'hazelnut'],
        'çilek': ['cilek', 'strawberry'],
        'portakal': ['orange'],
        'elma': ['apple'],
        'muz': ['banana'],
        'domates': ['tomato'],
        'salatalık': ['salatalik', 'cucumber'],
        'patates': ['potato'],
        'havuç': ['havuc', 'carrot'],
        'soğan': ['sogan', 'onion'],
        'sarımsak': ['sarimsak', 'garlic'],
        'biber': ['pepper'],
        'patlıcan': ['patlican', 'eggplant'],
        'kabak': ['zucchini'],
        'ıspanak': ['ispanak', 'spinach'],
        'mercimek': ['lentil'],
        'nohut': ['chickpea'],
        'pirinç': ['pirinc', 'rice'],
        'yulaf': ['oat'],
        'protein tozu': ['protein powder', 'whey'],
        'kreatin': ['creatine'],
    }

    _TURKCE_STRIP = str.maketrans('çğıöşüÇĞİÖŞÜ', 'cgiosuCGIOSU')

    isim = str(getattr(b, 'isim', '') or '').strip()
    isim_en = str(getattr(b, 'isim_ingilizce', '') or '').strip()
    marka = str(getattr(b, 'marka', '') or '').strip()

    # --- Tüm aday alias metinlerini topla ---
    candidates = []

    # 1. Orijinal isimler
    if isim:
        candidates.append(isim)
    if isim_en:
        candidates.append(isim_en)

    # 2. Türkçe karakter soyulmuş varyantlar
    if isim:
        stripped = isim.translate(_TURKCE_STRIP)
        if stripped.lower() != isim.lower():
            candidates.append(stripped)

    # 3. Marka + isim / isim + marka kombinasyonları
    if marka and isim:
        marka_lower = marka.lower()
        isim_lower = isim.lower()
        # Marka zaten isim'in başında veya sonunda değilse ekle
        if marka_lower not in isim_lower:
            candidates.append(f"{marka} {isim}")
            candidates.append(f"{isim} {marka}")
        # Marka'nın Türkçe karakter soyulmuş versiyonu
        marka_stripped = marka.translate(_TURKCE_STRIP)
        if marka_stripped.lower() != marka_lower:
            candidates.append(f"{marka_stripped} {isim}")

    # 4. Yaygın typo/çeviri varyasyonları
    isim_lower = isim.lower() if isim else ''
    for keyword, variants in _TYPO_MAP.items():
        if keyword in isim_lower:
            for variant in variants:
                replaced = isim_lower.replace(keyword, variant)
                if replaced != isim_lower:
                    candidates.append(replaced)

    # --- Alias'ları DB'ye yaz (idempotent) ---
    changed = False
    seen = set()
    for name in candidates:
        normalized = normalize_food_text(name)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        obj, created = BesinAliasModel.objects.get_or_create(
            besin=b,
            normalized=normalized,
            defaults={'isim': name, 'source': 'auto'},
        )
        if created:
            changed = True
        elif obj.source == 'auto' and obj.isim != name:
            obj.isim = name
            obj.save(update_fields=['isim', 'normalized'])
            changed = True
    return changed


def _choose_default_portion_name(portions):
    """UI icin en guvenli ilk secilecek porsiyon adini secer."""
    if not portions:
        return None

    names = [name for name, _grams in portions]
    exact_priority = (
        'Porsiyon',
        'Adet (Standart)',
        'Adet (Orta - M)',
        'Adet (Orta Boy)',
        'Adet',
        'Kase',
    )
    for preferred in exact_priority:
        if preferred in names:
            return preferred

    for name in names:
        lowered = name.casefold()
        if 'standart' in lowered or 'orta' in lowered:
            return name

    return names[0]


PORTION_TEMPLATES = [
    # 1. Yumurta
    {
        'match': {'keywords': ['yumurta'], 'exclude': ['makarna', 'tost']},
        'portions': [
            ('Adet (Küçük - S)', Decimal('48.0')),
            ('Adet (Orta - M)', Decimal('58.0')),
            ('Adet (Büyük - L)', Decimal('68.0')),
            ('Adet (Çok Büyük - XL)', Decimal('75.0')),
            ('Adet (Standart)', Decimal('55.0')),
            ('Yumurta Beyazı (1 adet)', Decimal('33.0')),
            ('Yumurta Sarısı (1 adet)', Decimal('17.0')),
        ]
    },
    # 2. Muz
    {
        'match': {'keywords': ['muz'], 'exclude': ['havuç', 'meyve', 'sebze']},
        'portions': [
            ('Adet', Decimal('120.0')),
            ('Yarım', Decimal('60.0')),
            ('Su Bardağı (Dilimlenmiş)', Decimal('150.0')),
            ('Yemek Kaşığı (Ezilmiş)', Decimal('15.0')),
            ('Porsiyon', Decimal('100.0')),
        ]
    },
    # 3. Avokado
    {
        'match': {'keywords': ['avokado']},
        'portions': [
            ('Adet', Decimal('150.0')),
            ('Yarım', Decimal('75.0')),
            ('Yemek Kaşığı (Ezilmiş)', Decimal('15.0')),
        ]
    },
    # 4. Kivi
    {
        'match': {'keywords': ['kivi']},
        'portions': [
            ('Adet', Decimal('75.0')),
            ('Yarım', Decimal('37.5')),
        ]
    },
    # 5. Mango
    {
        'match': {'keywords': ['mango']},
        'portions': [
            ('Adet', Decimal('200.0')),
            ('Dilim', Decimal('50.0')),
        ]
    },
    # 6. Elma
    {
        'match': {'keywords': ['elma'], 'exclude': ['sirke', 'suyu', 'aromalı', 'kabuğu', 'çiçeği']},
        'portions': [
            ('Adet (Küçük Boy)', Decimal('105.0')),
            ('Adet (Orta Boy)', Decimal('150.0')),
            ('Adet (Büyük Boy)', Decimal('195.0')),
            ('Dilim', Decimal('30.0')),
            ('Porsiyon', Decimal('120.0')),
        ]
    },
    # 7. Armut
    {
        'match': {'keywords': ['armut', 'armud'], 'exclude': ['sirke', 'suyu', 'aromalı', 'kabuğu', 'çiçeği']},
        'portions': [
            ('Adet (Küçük Boy)', Decimal('112.0')),
            ('Adet (Orta Boy)', Decimal('160.0')),
            ('Adet (Büyük Boy)', Decimal('208.0')),
            ('Dilim', Decimal('32.0')),
            ('Porsiyon', Decimal('120.0')),
        ]
    },
    # 8. Portakal
    {
        'match': {'keywords': ['portakal'], 'exclude': ['sirke', 'suyu', 'aromalı', 'kabuğu', 'çiçeği']},
        'portions': [
            ('Adet (Küçük Boy)', Decimal('126.0')),
            ('Adet (Orta Boy)', Decimal('180.0')),
            ('Adet (Büyük Boy)', Decimal('234.0')),
            ('Dilim', Decimal('36.0')),
            ('Porsiyon', Decimal('120.0')),
        ]
    },
    # 9. Şeftali
    {
        'match': {'keywords': ['şeftali'], 'exclude': ['sirke', 'suyu', 'aromalı', 'kabuğu', 'çiçeği']},
        'portions': [
            ('Adet (Küçük Boy)', Decimal('105.0')),
            ('Adet (Orta Boy)', Decimal('150.0')),
            ('Adet (Büyük Boy)', Decimal('195.0')),
            ('Dilim', Decimal('30.0')),
            ('Porsiyon', Decimal('120.0')),
        ]
    },
    # 10. Nar
    {
        'match': {'keywords': ['nar'], 'exclude': ['sirke', 'suyu', 'aromalı', 'kabuğu', 'çiçeği']},
        'portions': [
            ('Adet (Küçük Boy)', Decimal('196.0')),
            ('Adet (Orta Boy)', Decimal('280.0')),
            ('Adet (Büyük Boy)', Decimal('364.0')),
            ('Dilim', Decimal('56.0')),
            ('Porsiyon', Decimal('120.0')),
        ]
    },
    # 11. Ayva
    {
        'match': {'keywords': ['ayva'], 'exclude': ['sirke', 'suyu', 'aromalı', 'kabuğu', 'çiçeği']},
        'portions': [
            ('Adet (Küçük Boy)', Decimal('175.0')),
            ('Adet (Orta Boy)', Decimal('250.0')),
            ('Adet (Büyük Boy)', Decimal('325.0')),
            ('Dilim', Decimal('50.0')),
            ('Porsiyon', Decimal('120.0')),
        ]
    },
    # 12. Limon
    {
        'match': {'keywords': ['limon'], 'exclude': ['sirke', 'suyu', 'aromalı', 'kabuğu', 'çiçeği']},
        'portions': [
            ('Adet (Küçük Boy)', Decimal('56.0')),
            ('Adet (Orta Boy)', Decimal('80.0')),
            ('Adet (Büyük Boy)', Decimal('104.0')),
            ('Dilim', Decimal('16.0')),
            ('Porsiyon', Decimal('120.0')),
        ]
    },
    # 13. Greyfurt
    {
        'match': {'keywords': ['greyfurt'], 'exclude': ['sirke', 'suyu', 'aromalı', 'kabuğu', 'çiçeği']},
        'portions': [
            ('Adet (Küçük Boy)', Decimal('175.0')),
            ('Adet (Orta Boy)', Decimal('250.0')),
            ('Adet (Büyük Boy)', Decimal('325.0')),
            ('Dilim', Decimal('50.0')),
            ('Porsiyon', Decimal('120.0')),
        ]
    },
    # 14. Çilek
    {
        'match': {'keywords': ['çilek', 'çileğ'], 'exclude': ['sirke', 'suyu', 'reçel', 'marmelat', 'aromalı']},
        'portions': [
            ('Adet', Decimal('12.0')),
            ('Kase', Decimal('150.0')),
            ('Su Bardağı', Decimal('140.0')),
            ('Porsiyon', Decimal('100.0')),
        ]
    },
    # 15. Kiraz / Vişne
    {
        'match': {'keywords': ['kiraz', 'vişne'], 'exclude': ['sirke', 'suyu', 'reçel', 'marmelat', 'aromalı']},
        'portions': [
            ('Adet', Decimal('8.0')),
            ('Kase', Decimal('150.0')),
            ('Su Bardağı', Decimal('140.0')),
            ('Porsiyon', Decimal('100.0')),
        ]
    },
    # 16. Erik
    {
        'match': {'keywords': ['erik'], 'exclude': ['sirke', 'suyu', 'reçel', 'marmelat', 'aromalı']},
        'portions': [
            ('Adet', Decimal('20.0')),
            ('Kase', Decimal('150.0')),
            ('Su Bardağı', Decimal('140.0')),
            ('Porsiyon', Decimal('100.0')),
        ]
    },
    # 17. Kayısı
    {
        'match': {'keywords': ['kayısı'], 'exclude': ['sirke', 'suyu', 'reçel', 'marmelat', 'aromalı']},
        'portions': [
            ('Adet', Decimal('25.0')),
            ('Kase', Decimal('150.0')),
            ('Su Bardağı', Decimal('140.0')),
            ('Porsiyon', Decimal('100.0')),
        ]
    },
    # 18. İncir
    {
        'match': {'keywords': ['incir'], 'exclude': ['sirke', 'suyu', 'reçel', 'marmelat', 'aromalı']},
        'portions': [
            ('Adet', Decimal('40.0')),
            ('Kase', Decimal('150.0')),
            ('Su Bardağı', Decimal('140.0')),
            ('Porsiyon', Decimal('100.0')),
        ]
    },
    # 19. Mandalina
    {
        'match': {'keywords': ['mandalina'], 'exclude': ['sirke', 'suyu', 'reçel', 'marmelat', 'aromalı']},
        'portions': [
            ('Adet', Decimal('75.0')),
            ('Kase', Decimal('150.0')),
            ('Su Bardağı', Decimal('140.0')),
            ('Porsiyon', Decimal('100.0')),
        ]
    },
    # 20. Hurma
    {
        'match': {'keywords': ['hurma'], 'exclude': ['sirke', 'suyu', 'reçel', 'marmelat', 'aromalı']},
        'portions': [
            ('Adet', Decimal('10.0')),
            ('Kase', Decimal('150.0')),
            ('Su Bardağı', Decimal('140.0')),
            ('Porsiyon', Decimal('100.0')),
        ]
    },
    # 21. Yaban Mersini
    {
        'match': {'keywords': ['yaban mersini', 'blueberries'], 'exclude': ['sirke', 'suyu', 'reçel', 'marmelat', 'aromalı']},
        'portions': [
            ('Adet', Decimal('1.5')),
            ('Kase', Decimal('150.0')),
            ('Su Bardağı', Decimal('140.0')),
            ('Porsiyon', Decimal('100.0')),
        ]
    },
    # 22. Üzüm
    {
        'match': {'keywords': ['üzüm'], 'exclude': ['sirke', 'suyu', 'reçel', 'marmelat', 'aromalı']},
        'portions': [
            ('Adet', Decimal('5.0')),
            ('Kase', Decimal('150.0')),
            ('Su Bardağı', Decimal('140.0')),
            ('Porsiyon', Decimal('100.0')),
            ('Salkım (Küçük)', Decimal('50.0')),
            ('Salkım (Büyük)', Decimal('150.0')),
        ]
    },
    # 23. Kestane
    {
        'match': {'keywords': ['kestane'], 'exclude': ['sirke', 'suyu', 'reçel', 'marmelat', 'aromalı']},
        'portions': [
            ('Adet', Decimal('15.0')),
            ('Kase', Decimal('150.0')),
            ('Su Bardağı', Decimal('140.0')),
            ('Porsiyon', Decimal('100.0')),
        ]
    },
    # 24. Diğer Küçük Meyveler
    {
        'match': {'keywords': ['karadut', 'böğürtlen', 'ahududu', 'goji berry'], 'exclude': ['sirke', 'suyu', 'reçel', 'marmelat', 'aromalı']},
        'portions': [
            ('Adet', Decimal('10.0')),
            ('Kase', Decimal('150.0')),
            ('Su Bardağı', Decimal('140.0')),
            ('Porsiyon', Decimal('100.0')),
        ]
    },
    # 25. Karpuz
    {
        'match': {'keywords': ['karpuz']},
        'portions': [
            ('Dilim', Decimal('150.0')),
            ('Kase (Küp Doğranmış)', Decimal('150.0')),
            ('Porsiyon', Decimal('200.0')),
        ]
    },
    # 26. Kavun
    {
        'match': {'keywords': ['kavun']},
        'portions': [
            ('Dilim', Decimal('120.0')),
            ('Kase (Küp Doğranmış)', Decimal('150.0')),
            ('Porsiyon', Decimal('200.0')),
        ]
    },
    # 27. Ananas
    {
        'match': {'keywords': ['ananas']},
        'portions': [
            ('Dilim', Decimal('80.0')),
            ('Kase (Küp Doğranmış)', Decimal('150.0')),
            ('Porsiyon', Decimal('200.0')),
        ]
    },
    # 28. Çorba
    {
        'match': {'keywords': ['çorba']},
        'portions': [
            ('Kase', Decimal('250.0')),
            ('Kepçe', Decimal('150.0')),
            ('Porsiyon', Decimal('300.0')),
        ]
    },
    # 29. Lavaş / Tortilla
    {
        'match': {'keywords': ['lavaş', 'tortilla'], 'exclude': ['kırıntı', 'un']},
        'portions': [
            ('Adet/Yaprak', Decimal('60.0')),
            ('Yarım Yaprak', Decimal('30.0')),
        ]
    },
    # 30. Pide
    {
        'match': {'keywords': ['pide'], 'exclude': ['kırıntı', 'un']},
        'portions': [
            ('Dilim', Decimal('30.0')),
            ('Porsiyon (1/8 Pide)', Decimal('45.0')),
            ('Adet', Decimal('350.0')),
        ]
    },
    # 31. Simit
    {
        'match': {'keywords': ['simit'], 'exclude': ['kırıntı', 'un']},
        'portions': [
            ('Adet', Decimal('100.0')),
            ('Yarım', Decimal('50.0')),
            ('Çeyrek', Decimal('25.0')),
        ]
    },
    # 32. Poğaça / Açma / Kruvasan
    {
        'match': {'keywords': ['poğaça', 'açma', 'kruvasan'], 'exclude': ['kırıntı', 'un']},
        'portions': [
            ('Adet', Decimal('80.0')),
        ]
    },
    # 33. Tost
    {
        'match': {'keywords': ['tost'], 'exclude': ['kırıntı', 'un']},
        'portions': [
            ('Dilim', Decimal('30.0')),
            ('Adet (Bütün)', Decimal('120.0')),
        ]
    },
    # 34. Sandviç
    {
        'match': {'keywords': ['sandviç'], 'exclude': ['kırıntı', 'un']},
        'portions': [
            ('Adet', Decimal('150.0')),
        ]
    },
    # 35. Yufka
    {
        'match': {'keywords': ['yufka'], 'exclude': ['kırıntı', 'un']},
        'portions': [
            ('Yaprak', Decimal('150.0')),
        ]
    },
    # 36. Börek
    {
        'match': {'keywords': ['börek'], 'exclude': ['kırıntı', 'un']},
        'portions': [
            ('Porsiyon', Decimal('150.0')),
            ('Dilim', Decimal('75.0')),
            ('Adet (Sigara/Kalem)', Decimal('15.0')),
        ]
    },
    # 37. Diğer Ekmekler
    {
        'match': {'keywords': ['ekmek', 'ekmeğ'], 'exclude': ['kırıntı', 'un']},
        'portions': [
            ('Dilim', Decimal('25.0')),
            ('Adet (Bütün)', Decimal('250.0')),
        ]
    },
    # 38. Süzme Yoğurt
    {
        'match': {'all_keywords': ['yoğurt', 'süzme']},
        'portions': [
            ('Yemek Kaşığı', Decimal('25.0')),
            ('Kase', Decimal('150.0')),
            ('Porsiyon', Decimal('200.0')),
        ]
    },
    # 39. Yoğurt / Yoğurd
    {
        'match': {'keywords': ['yoğurt', 'yoğurd'], 'exclude': ['peynir', 'toz', 'yağ', 'tatlı', 'çikolata', 'dondurma']},
        'portions': [
            ('Yemek Kaşığı', Decimal('25.0')),
            ('Kase', Decimal('200.0')),
            ('Porsiyon', Decimal('200.0')),
        ]
    },
    # 40. Krema
    {
        'match': {'keywords': ['krema'], 'exclude': ['peynir', 'toz', 'yağ', 'tatlı', 'çikolata', 'dondurma']},
        'portions': [
            ('Yemek Kaşığı', Decimal('15.0')),
            ('Tatlı Kaşığı', Decimal('5.0')),
            ('Kutu (200 ml)', Decimal('200.0')),
        ]
    },
    # 41. Süt / Ayran / Kefir / Süt alternatifleri
    {
        'match': {'keywords': ['süt', 'ayran', 'kefir'], 'exclude': ['peynir', 'toz', 'yağ', 'tatlı', 'çikolata', 'dondurma']},
        'portions': [
            ('Su Bardağı', Decimal('200.0')),
            ('Çay Bardağı', Decimal('100.0')),
            ('Yemek Kaşığı', Decimal('15.0')),
            ('Porsiyon', Decimal('200.0')),
        ]
    },
    # 42. Protein tozu / Whey / Protein powder
    {
        'match': {'keywords': ['protein tozu', 'whey', 'protein powder', 'supplement']},
        'portions': [
            ('Ölçek (Scoop)', Decimal('30.0')),
            ('Porsiyon', Decimal('30.0')),
            ('Yemek Kaşığı', Decimal('10.0')),
        ]
    },
    # 43. Creatine / Kreatin / Glutamin
    {
        'match': {'keywords': ['creatine', 'kreatin', 'glutamin']},
        'portions': [
            ('Ölçek (Scoop)', Decimal('5.0')),
            ('Porsiyon', Decimal('5.0')),
        ]
    },
    # 44. Pre-workout / BCAA
    {
        'match': {'keywords': ['pre-workout', 'bcaa']},
        'portions': [
            ('Ölçek (Scoop)', Decimal('10.0')),
            ('Porsiyon', Decimal('10.0')),
        ]
    },
    # 45. Yulaf
    {
        'match': {'keywords': ['yulaf'], 'exclude': ['un']},
        'portions': [
            ('Yemek Kaşığı', Decimal('10.0')),
            ('Su Bardağı', Decimal('90.0')),
            ('Porsiyon', Decimal('40.0')),
            ('Porsiyon (Standart - 30g)', Decimal('30.0')),
        ]
    },
    # 46. Pişmiş Gıdalar (Pilav, Makarna, vb.)
    {
        'match': {'keywords': ['pilav', 'makarna', 'pişmiş', 'haşlanmış', 'erişte', 'mantı', 'yemek', 'yemeğ'], 'exclude': ['un', 'çorba']},
        'portions': [
            ('Yemek Kaşığı', Decimal('25.0')),
            ('Servis Kaşığı', Decimal('50.0')),
            ('Su Bardağı', Decimal('140.0')),
            ('Porsiyon', Decimal('150.0')),
        ]
    },
    # 47. Kuru Tahıllar / Bakliyatlar
    {
        'match': {'keywords': ['pirinç', 'bulgur', 'makarna', 'kinoa', 'mercimek', 'mercimeğ', 'nohut', 'fasulye', 'bakla', 'erişte', 'kuskus', 'mantı', 'bezelye', 'barbunya'], 'exclude': ['un', 'çorba']},
        'portions': [
            ('Yemek Kaşığı', Decimal('15.0')),
            ('Su Bardağı', Decimal('180.0')),
            ('Çay Bardağı', Decimal('90.0')),
        ]
    },
    # 48. Bal
    {
        'match': {'keywords': ['bal'], 'exclude': ['hindistan', 'fıstık', 'fındık', 'kakao', 'ezme', 'sütü', 'krema']},
        'portions': [
            ('Yemek Kaşığı', Decimal('20.0')),
            ('Tatlı Kaşığı', Decimal('8.0')),
            ('Çay Kaşığı', Decimal('4.0')),
        ]
    },
    # 49. Sürülebilir / Pekmez / Reçel / Tahin / Ezmeler / Soslar
    {
        'match': {'keywords': ['pekmez', 'tahin', 'fıstık ezmesi', 'fındık ezmesi', 'kakaolu krema', 'çikolata ezmesi', 'reçel', 'marmelat', 'ezme', 'mayonez', 'ketçap', 'hardal', 'humus', 'sos']},
        'portions': [
            ('Yemek Kaşığı', Decimal('15.0')),
            ('Tatlı Kaşığı', Decimal('8.0')),
            ('Çay Kaşığı', Decimal('4.0')),
        ]
    },
    # 50. Tereyağ
    {
        'match': {'keywords': ['tereyağ']},
        'portions': [
            ('Yemek Kaşığı', Decimal('13.0')),
            ('Tatlı Kaşığı', Decimal('5.0')),
            ('Çay Kaşığı', Decimal('2.5')),
            ('Küçük Paket (Otel Boy)', Decimal('10.0')),
        ]
    },
    # 51. Diğer Yağlar
    {
        'match': {'keywords': ['yağ'], 'exclude': ['hindistan', 'fıstık', 'fındık', 'kakao', 'ezme', 'sütü', 'krema']},
        'portions': [
            ('Yemek Kaşığı', Decimal('13.0')),
            ('Tatlı Kaşığı', Decimal('5.0')),
            ('Çay Kaşığı', Decimal('2.5')),
        ]
    },
    # 52. Ceviz
    {
        'match': {'keywords': ['ceviz'], 'exclude': ['ezme', 'yağ', 'sütü']},
        'portions': [
            ('Adet', Decimal('5.0')),
            ('Avuç', Decimal('20.0')),
            ('Yemek Kaşığı', Decimal('12.0')),
        ]
    },
    # 53. Badem
    {
        'match': {'keywords': ['badem'], 'exclude': ['ezme', 'yağ', 'sütü']},
        'portions': [
            ('Adet', Decimal('1.2')),
            ('Avuç', Decimal('20.0')),
            ('Yemek Kaşığı', Decimal('12.0')),
        ]
    },
    # 54. Fındık
    {
        'match': {'keywords': ['fındık', 'fındığ'], 'exclude': ['ezme', 'yağ', 'sütü']},
        'portions': [
            ('Adet', Decimal('1.0')),
            ('Avuç', Decimal('20.0')),
            ('Yemek Kaşığı', Decimal('12.0')),
        ]
    },
    # 55. Fıstık
    {
        'match': {'keywords': ['fıstık', 'fıstığ'], 'exclude': ['ezme', 'yağ', 'sütü']},
        'portions': [
            ('Adet', Decimal('0.8')),
            ('Avuç', Decimal('20.0')),
            ('Yemek Kaşığı', Decimal('12.0')),
        ]
    },
    # 56. Kaju
    {
        'match': {'keywords': ['kaju'], 'exclude': ['ezme', 'yağ', 'sütü']},
        'portions': [
            ('Adet', Decimal('1.5')),
            ('Avuç', Decimal('20.0')),
            ('Yemek Kaşığı', Decimal('12.0')),
        ]
    },
    # 57. Zeytin
    {
        'match': {'keywords': ['zeytin']},
        'portions': [
            ('Adet', Decimal('5.0')),
            ('Avuç', Decimal('20.0')),
            ('Yemek Kaşığı', Decimal('12.0')),
            ('Porsiyon (5 Adet)', Decimal('25.0')),
        ]
    },
    # 58. Leblebi
    {
        'match': {'keywords': ['leblebi']},
        'portions': [
            ('Adet', Decimal('0.5')),
            ('Avuç', Decimal('20.0')),
            ('Yemek Kaşığı', Decimal('12.0')),
        ]
    },
    # 59. Kabak Çekirdeği / Ayçekirdeği / Çekirdek
    {
        'match': {'keywords': ['çekirdek', 'kabak çekirdeğ', 'ayçekirdeğ'], 'exclude': ['ezme', 'yağ', 'sütü']},
        'portions': [
            ('Adet', Decimal('0.2')),
            ('Avuç', Decimal('20.0')),
            ('Yemek Kaşığı', Decimal('12.0')),
        ]
    },
    # 60. Unlar / Şeker / Toz maddeler
    {
        'match': {'keywords': ['un', 'unu', 'nişasta', 'kakao', 'pudra şekeri', 'toz şeker', 'şeker', 'irmik', 'tuz']},
        'portions': [
            ('Yemek Kaşığı', Decimal('10.0')),
            ('Su Bardağı', Decimal('110.0')),
            ('Tatlı Kaşığı', Decimal('5.0')),
            ('Çay Kaşığı', Decimal('2.5')),
        ]
    },
    # 61. Kaşar Peyniri / Rende Peynir / Süzme Peynir
    {
        'match': {'keywords': ['peynir'], 'all_keywords': ['peynir'], 'exclude': ['krem', 'labne', 'lor', 'tulum']},
        'portions': [
            ('Dilim', Decimal('20.0')),
            ('Kalıp (Küçük Boy)', Decimal('150.0')),
            ('Kalıp (Büyük Boy)', Decimal('500.0')),
            ('Yemek Kaşığı (Rendelenmiş)', Decimal('6.0')),
        ]
    },
    # 62. Sürülebilir Peynirler (Labne, Lor, Tulum, Krem)
    {
        'match': {'keywords': ['peynir'], 'all_keywords': ['peynir']},
        'portions': [
            ('Dilim', Decimal('30.0')),
            ('Kalıp (Küçük Boy)', Decimal('150.0')),
            ('Kalıp (Büyük Boy)', Decimal('500.0')),
            ('Yemek Kaşığı', Decimal('15.0')),
            ('Tatlı Kaşığı', Decimal('7.0')),
        ]
    },
    # 63. Diğer Peynirler
    {
        'match': {'keywords': ['peynir']},
        'portions': [
            ('Dilim', Decimal('30.0')),
            ('Kalıp (Küçük Boy)', Decimal('150.0')),
            ('Kalıp (Büyük Boy)', Decimal('500.0')),
        ]
    },
    # 64. Burger / Hamburger
    {
        'match': {'keywords': ['burger', 'hamburger']},
        'portions': [
            ('Adet', Decimal('120.0')),
            ('Porsiyon', Decimal('120.0')),
        ]
    },
    # 65. Şinitzel / Schnitzel
    {
        'match': {'keywords': ['şinitzel', 'schnitzel']},
        'portions': [
            ('Adet', Decimal('100.0')),
            ('Porsiyon', Decimal('120.0')),
        ]
    },
    # 66. Nugget
    {
        'match': {'keywords': ['nugget']},
        'portions': [
            ('Adet', Decimal('20.0')),
            ('Porsiyon', Decimal('120.0')),
        ]
    },
    # 67. Falafel
    {
        'match': {'keywords': ['falafel']},
        'portions': [
            ('Adet', Decimal('15.0')),
            ('Porsiyon', Decimal('120.0')),
        ]
    },
    # 68. Köfteler
    {
        'match': {'keywords': ['köfte']},
        'portions': [
            ('Adet', Decimal('20.0')),
            ('Porsiyon', Decimal('120.0')),
        ]
    },
    # 69. Chicken Baget
    {
        'match': {'keywords': ['baget']},
        'portions': [
            ('Adet (Baget)', Decimal('100.0')),
            ('Porsiyon', Decimal('200.0')),
        ]
    },
    # 70. Chicken But
    {
        'match': {'keywords': ['but']},
        'portions': [
            ('Adet (But)', Decimal('150.0')),
            ('Porsiyon', Decimal('250.0')),
        ]
    },
    # 71. Chicken Kanat
    {
        'match': {'keywords': ['kanat']},
        'portions': [
            ('Adet (Kanat)', Decimal('30.0')),
            ('Porsiyon (6 Adet)', Decimal('180.0')),
        ]
    },
    # 72. Pastırma
    {
        'match': {'keywords': ['pastırma']},
        'portions': [
            ('Dilim', Decimal('5.0')),
            ('Adet', Decimal('5.0')),
        ]
    },
    # 73. Jambon
    {
        'match': {'keywords': ['jambon']},
        'portions': [
            ('Dilim', Decimal('15.0')),
            ('Adet', Decimal('15.0')),
        ]
    },
    # 74. Sosis
    {
        'match': {'keywords': ['sosis']},
        'portions': [
            ('Dilim', Decimal('30.0')),
            ('Adet', Decimal('30.0')),
        ]
    },
    # 75. Salam / Sucuk
    {
        'match': {'keywords': ['salam', 'sucuk', 'sucuğ']},
        'portions': [
            ('Dilim', Decimal('8.0')),
            ('Adet', Decimal('8.0')),
        ]
    },
    # 76. Ton Balığı
    {
        'match': {'keywords': ['ton balığı']},
        'portions': [
            ('Kutu (Küçük Boy)', Decimal('80.0')),
            ('Kutu (Büyük Boy)', Decimal('160.0')),
        ]
    },
    # 77. Et / Tavuk / Balık (Diğer)
    {
        'match': {'keywords': ['tavuk', 'tavuğ', 'biftek', 'antrikot', 'pirzola', 'göğsü', 'balık', 'balığ', 'levrek', 'somon', 'mezgit', 'hamsi', 'istavrit', 'hindi', 'kıyma', 'dana', 'kuzu', 'ciğer', 'karides', 'kalamar', 'midye', 'bonfile', 'kuşbaşı', 'et '], 'exclude': ['suyu', 'bulyon', 'çorba']},
        'portions': [
            ('Porsiyon', Decimal('150.0')),
            ('Dilim/Adet', Decimal('150.0')),
        ]
    },
    # 78. Patates / Havuç
    {
        'match': {'keywords': ['patates', 'havuç'], 'exclude': ['çorba', 'cips', 'turşusu', 'sos', 'pul', 'toz', 'salça', 'salçası', 'baharat', 'kurutulmuş', 'kuru']},
        'portions': [
            ('Adet (Küçük Boy)', Decimal('105.0')),
            ('Adet (Orta Boy)', Decimal('150.0')),
            ('Adet (Büyük Boy)', Decimal('195.0')),
            ('Porsiyon', Decimal('150.0')),
        ]
    },
    # 79. Domates / Salatalık / Soğan / Kabak / Patlıcan / Enginar
    {
        'match': {'keywords': ['domates', 'salatalık', 'soğan', 'kabak', 'patlıcan', 'enginar'], 'exclude': ['çorba', 'cips', 'turşusu', 'sos', 'pul', 'toz', 'salça', 'salçası', 'baharat', 'kurutulmuş', 'kuru']},
        'portions': [
            ('Adet (Küçük Boy)', Decimal('105.0')),
            ('Adet (Orta Boy)', Decimal('150.0')),
            ('Adet (Büyük Boy)', Decimal('195.0')),
            ('Porsiyon', Decimal('150.0')),
        ]
    },
    # 80. Mantar
    {
        'match': {'keywords': ['mantar']},
        'portions': [
            ('Adet', Decimal('15.0')),
            ('Kase', Decimal('100.0')),
            ('Su Bardağı (Doğranmış)', Decimal('70.0')),
        ]
    },
    # 81. Brokoli / Karnabahar
    {
        'match': {'keywords': ['brokoli', 'karnabahar']},
        'portions': [
            ('Çiçek (Küçük)', Decimal('10.0')),
            ('Çiçek (Büyük)', Decimal('35.0')),
            ('Su Bardağı (Doğranmış)', Decimal('90.0')),
            ('Porsiyon', Decimal('150.0')),
        ]
    },
    # 82. Diğer Sebzeler
    {
        'match': {'keywords': ['lahana', 'bamya', 'kereviz', 'pırasa', 'ıspanak']},
        'portions': [
            ('Adet (Küçük Boy)', Decimal('77.0')),
            ('Adet (Orta Boy)', Decimal('110.0')),
            ('Adet (Büyük Boy)', Decimal('143.0')),
            ('Porsiyon', Decimal('150.0')),
        ]
    },
    # 83. Sarımsak
    {
        'match': {'keywords': ['sarımsak']},
        'portions': [
            ('Diş', Decimal('3.0')),
            ('Baş (Bütün)', Decimal('40.0')),
        ]
    },
    # 84. Marul
    {
        'match': {'keywords': ['marul']},
        'portions': [
            ('Demet', Decimal('150.0')),
            ('Porsiyon', Decimal('50.0')),
            ('Yaprak', Decimal('10.0')),
        ]
    },
    # 85. Diğer Yeşillikler
    {
        'match': {'keywords': ['maydanoz', 'roka', 'nane', 'dereotu', 'tere', 'fesleğen']},
        'portions': [
            ('Demet', Decimal('150.0')),
            ('Porsiyon', Decimal('50.0')),
        ]
    },
    # 86. Bebe Bisküvisi
    {
        'match': {'keywords': ['bebe bisküvi']},
        'portions': [
            ('Adet', Decimal('2.5')),
            ('Paket (Standart)', Decimal('80.0')),
        ]
    },
    # 87. Çikolata
    {
        'match': {'keywords': ['çikolata']},
        'portions': [
            ('Adet', Decimal('5.0')),
            ('Paket (Standart)', Decimal('80.0')),
            ('Tablet (Bütün)', Decimal('80.0')),
        ]
    },
    # 88. Kurabiye
    {
        'match': {'keywords': ['kurabiye']},
        'portions': [
            ('Adet', Decimal('20.0')),
            ('Paket (Standart)', Decimal('80.0')),
        ]
    },
    # 89. Bar
    {
        'match': {'keywords': ['barı', 'bar']},
        'portions': [
            ('Adet', Decimal('40.0')),
            ('Paket (Standart)', Decimal('80.0')),
        ]
    },
    # 90. Diğer Atıştırmalıklar
    {
        'match': {'keywords': ['bisküvi', 'kraker', 'gofret', 'kek', 'cips', 'halley', 'gofreti', 'keki', 'lokum', 'şekerleme']},
        'portions': [
            ('Adet', Decimal('6.0')),
            ('Paket (Standart)', Decimal('80.0')),
        ]
    },
    # 91. Pizza
    {
        'match': {'keywords': ['pizza']},
        'portions': [
            ('Dilim', Decimal('100.0')),
            ('Adet (Bütün - Orta)', Decimal('400.0')),
        ]
    },
    # 92. Lahmacun
    {
        'match': {'keywords': ['lahmacun']},
        'portions': [
            ('Adet', Decimal('120.0')),
        ]
    },
    # 93. Dürüm
    {
        'match': {'keywords': ['dürüm']},
        'portions': [
            ('Adet', Decimal('250.0')),
        ]
    },
    # 94. Kumpir
    {
        'match': {'keywords': ['kumpir']},
        'portions': [
            ('Adet', Decimal('400.0')),
        ]
    },
    # 95. Diğer Yemekler
    {
        'match': {'keywords': ['makarna', 'pilav', 'mantı', 'döner', 'kebap', 'yemek', 'yemeğ']},
        'portions': [
            ('Porsiyon', Decimal('200.0')),
        ]
    },
    # 96. Çay / Kahve
    {
        'match': {'keywords': ['çay', 'kahve'], 'exclude': ['kek', 'pasta', 'reçel', 'tatlı']},
        'portions': [
            ('Su Bardağı', Decimal('200.0')),
            ('Cam Şişe', Decimal('250.0')),
            ('Kutu (330 ml)', Decimal('330.0')),
            ('Çay Bardağı', Decimal('100.0')),
            ('Fincan', Decimal('150.0')),
            ('Kupa/Mug', Decimal('250.0')),
        ]
    },
    # 97. Diğer İçecekler
    {
        'match': {'keywords': ['soda', 'kola', 'cola', 'fanta', 'gazoz', 'bira', 'şarap', 'rakı', 'viski', 'votka', 'likör', 'meyve suyu', 'salep', 'sıcak çikolata', 'su '], 'exclude': ['kek', 'pasta', 'reçel', 'tatlı']},
        'portions': [
            ('Su Bardağı', Decimal('200.0')),
            ('Cam Şişe', Decimal('250.0')),
            ('Kutu (330 ml)', Decimal('330.0')),
        ]
    }
]


def _matches_template(name_lower, match_cfg):
    exclude = match_cfg.get('exclude', [])
    if any(ex in name_lower for ex in exclude):
        return False
        
    all_kw = match_cfg.get('all_keywords', [])
    if all_kw and not all(kw in name_lower for kw in all_kw):
        return False
        
    any_kw = match_cfg.get('keywords', [])
    if any_kw and not any(kw in name_lower for kw in any_kw):
        return False
        
    return True


def seed_portions_for_food(b, BesinPorsiyonModel):
    """Besine ait standart porsiyonlari idempotent sekilde ekler/gunceller.

    Eski porsiyonlari silmez; ogun gecmisini ve elle eklenmis ozel birimleri
    korur. Herhangi bir ekleme/guncelleme olursa True dondurur.
    """
    from decimal import Decimal
    import re
    from django.utils import timezone

    name_lower = b.isim.lower()
    portions = []
    
    size_pattern = re.compile(r'\b(\d+(?:[.,]\d+)?)\s*(g|gr|gram|ml|mililitre|cl|lt|l|litre)\b', re.IGNORECASE)
    
    # Extract package size if present
    match = size_pattern.search(b.isim)
    extracted_g = None
    if match:
        val_str = match.group(1).replace(',', '.')
        try:
            extracted_g = Decimal(val_str)
            unit_lower = match.group(2).lower()
            if unit_lower == 'cl':
                extracted_g *= 10
            elif unit_lower in ('lt', 'l', 'litre'):
                extracted_g *= 1000
        except Exception:
            extracted_g = None
            
    # Find matching template
    matched_template = None
    for template in PORTION_TEMPLATES:
        if _matches_template(name_lower, template['match']):
            matched_template = template
            break
            
    if matched_template:
        # Copy portions from template
        portions = list(matched_template['portions'])
        
    # If size was extracted from food name, add custom portion for it
    if extracted_g:
        is_liquid = any(x in name_lower for x in ['ml', 'mililitre', 'cl', 'litre', 'l '])
        lbl_type = 'Kutu/Şişe' if is_liquid else 'Paket'
        portions.insert(0, (f'{lbl_type} ({extracted_g} {"ml" if is_liquid else "g"})', extracted_g))
        portions.insert(1, ('Porsiyon', extracted_g))
        
    # Fallback default portion if none exists or as a generic option
    if not portions:
        portions = [
            ('Porsiyon (100g)', Decimal('100.0')),
            ('Porsiyon', Decimal('100.0')),
        ]
        
    # Ensure we don't have duplicate portion names for this food.
    seen_names = set()
    normalized = []
    for p_name, p_g in portions:
        if p_name in seen_names:
            continue
        seen_names.add(p_name)
        normalized.append((p_name, p_g))

    default_name = _choose_default_portion_name(normalized)
    model_fields = {field.name for field in BesinPorsiyonModel._meta.fields}
    changed = False

    for index, (p_name, p_g) in enumerate(normalized):
        desired = {'gram_esdegeri': p_g}
        if 'sira' in model_fields:
            desired['sira'] = index * 10
        if 'varsayilan' in model_fields:
            desired['varsayilan'] = p_name == default_name

        obj, created = BesinPorsiyonModel.objects.get_or_create(
            besin=b,
            isim=p_name,
            defaults=desired,
        )
        if created:
            changed = True
            continue

        update_fields = []
        for field_name, wanted in desired.items():
            if getattr(obj, field_name) != wanted:
                setattr(obj, field_name, wanted)
                update_fields.append(field_name)
        if update_fields:
            obj.save(update_fields=update_fields)
            changed = True

    if 'varsayilan' in model_fields:
        stale_default_count = (
            BesinPorsiyonModel.objects
            .filter(besin=b, varsayilan=True)
            .exclude(isim__in=seen_names)
            .update(varsayilan=False)
        )
        changed = changed or bool(stale_default_count)

    if changed and any(field.name == 'updated_at' for field in b._meta.fields):
        b.__class__.objects.filter(pk=b.pk).update(updated_at=timezone.now())
    return changed


def import_foods(BesinModel, data_dir, *, log=None, dry_run=False):
    """JSON dosyalarini BesinModel tablosuna idempotent upsert eder.

    Donen: {'toplam', 'yeni', 'guncellenen', 'degismeyen'} istatistik dict'i.
    dry_run=True ise ayni eslestirme/degisim analizi yapilir ama DB'ye yazilmaz.
    """
    from django.db.models import Q
    from django.utils import timezone

    records = load_food_records(data_dir)

    model_fields = _model_field_names(BesinModel)
    compare_fields = tuple(f for f in _COMPARE_FIELDS if f in model_fields)

    # Veri dosyasindaki elle yazilmis eşanlamlilar; kayit yazildiktan sonra
    # BesinAlias'a islenecek (bkz. curated_aliaslari_uygula).
    curated_by_kaynak = {
        rec['kaynak_id']: rec.get('curated_aliases') or []
        for rec in records
        if rec.get('kaynak_id') and rec.get('curated_aliases')
    }

    incoming_kaynak_ids = {rec['kaynak_id'] for rec in records if rec.get('kaynak_id')}
    incoming_barkods = {rec['barkod'] for rec in records if rec.get('barkod')}
    incoming_generic_isims = {
        _norm_isim(rec['isim'])
        for rec in records
        if rec.get('isim') and not rec.get('barkod')
    }

    # Kaynak ID ve barkod alanlari indexlidir; buyuyen veri setlerinde bu iki
    # lookup tum tabloyu cekmeden mevcut kayitlari yakalar. Isim backfill'i ise
    # yalniz eski kaynak_id'siz generic satirlar icindir ve Turkce karakterlerde
    # DB LOWER()/collation farklarina dusmemek icin Python _norm_isim kullanir.
    existing_by_pk = {}
    for obj in _fetch_existing_by_field(BesinModel, 'kaynak_id', incoming_kaynak_ids):
        existing_by_pk[obj.pk] = obj
    for obj in _fetch_existing_by_field(BesinModel, 'barkod', incoming_barkods):
        existing_by_pk[obj.pk] = obj

    if incoming_generic_isims:
        source_less_qs = BesinModel.objects.filter(
            Q(kaynak_id__isnull=True) | Q(kaynak_id='')
        )
        for obj in source_less_qs.iterator(chunk_size=1000):
            if _norm_isim(obj.isim) in incoming_generic_isims:
                existing_by_pk[obj.pk] = obj

    existing = list(existing_by_pk.values())

    by_kaynak = {b.kaynak_id: b for b in existing if b.kaynak_id}
    by_barkod = {b.barkod: b for b in existing if b.barkod}
    by_isim = {}
    for b in existing:
        if not b.kaynak_id:
            by_isim.setdefault(_norm_isim(b.isim), b)

    created = updated = unchanged = 0
    seen_kaynak, seen_barkod, to_create = set(), set(), []
    to_update = []
    updated_objs_for_seeding = []

    for rec in records:
        kid = rec['kaynak_id']
        if kid in seen_kaynak:
            continue  # JSON ici tekrar koruması
        seen_kaynak.add(kid)
        bk = rec['barkod']
        if bk:
            if bk in seen_barkod:
                rec = dict(rec, barkod=None)  # ayni barkod ikinci kez -> unique cakismasini onle
                bk = None
            else:
                seen_barkod.add(bk)

        obj = by_kaynak.get(kid)
        if obj is None and bk:
            obj = by_barkod.get(bk)
        if obj is None and bk is None:
            obj = by_isim.get(_norm_isim(rec['isim']))

        if obj is None:
            to_create.append(BesinModel(**_record_for_model(rec, BesinModel)))
            created += 1
            continue

        changed = False
        for f in compare_fields:
            if getattr(obj, f) != rec[f]:
                setattr(obj, f, rec[f])
                changed = True
        if changed:
            if not dry_run:
                if 'updated_at' in model_fields:
                    obj.updated_at = timezone.now()
                to_update.append(obj)
                updated_objs_for_seeding.append(obj)
            updated += 1
        else:
            unchanged += 1

    if to_update and not dry_run:
        # bulk_update update_fields with updated_at if present
        fields_to_update = list(compare_fields)
        if 'updated_at' in model_fields:
            fields_to_update.append('updated_at')
        BesinModel.objects.bulk_update(to_update, fields=fields_to_update, batch_size=500)

        # Seed portions and sync aliases for updated foods
        try:
            BesinPorsiyonModel = BesinModel._meta.apps.get_model('posts', 'BesinPorsiyon')
            for obj in updated_objs_for_seeding:
                seed_portions_for_food(obj, BesinPorsiyonModel)
        except Exception:
            pass
        try:
            BesinAliasModel = BesinModel._meta.apps.get_model('posts', 'BesinAlias')
            for obj in updated_objs_for_seeding:
                sync_aliases_for_food(obj, BesinAliasModel)
        except Exception:
            pass

    if to_create and not dry_run:
        BesinModel.objects.bulk_create(to_create, batch_size=500)
        try:
            BesinPorsiyonModel = BesinModel._meta.apps.get_model('posts', 'BesinPorsiyon')
            new_source_ids = [b.kaynak_id for b in to_create if b.kaynak_id]
            new_created_objs = BesinModel.objects.filter(kaynak_id__in=new_source_ids)
            for b in new_created_objs:
                seed_portions_for_food(b, BesinPorsiyonModel)
        except Exception:
            pass
        try:
            BesinAliasModel = BesinModel._meta.apps.get_model('posts', 'BesinAlias')
            new_source_ids = [b.kaynak_id for b in to_create if getattr(b, 'kaynak_id', None)]
            new_created_objs = BesinModel.objects.filter(kaynak_id__in=new_source_ids)
            for b in new_created_objs:
                sync_aliases_for_food(b, BesinAliasModel)
        except Exception:
            pass

    # Curated alias'lar DEGISIKLIKTEN BAGIMSIZ uygulanir. Yukaridaki iki blok
    # yalniz yeni/guncellenen kayitlari isliyor; veri dosyasina sonradan alias
    # eklendiginde kaydin kendisi degismedigi icin "degismeyen" sayilir ve
    # alias'lar hic yazilmazdi. Tek sorguda hepsini tarayip eksikleri tamamliyoruz
    # (get_or_create oldugu icin tekrar calistirmak zararsiz).
    if curated_by_kaynak and not dry_run:
        try:
            BesinAliasModel = BesinModel._meta.apps.get_model('posts', 'BesinAlias')
            hedefler = BesinModel.objects.filter(kaynak_id__in=list(curated_by_kaynak))
            for b in hedefler.iterator(chunk_size=500):
                curated_aliaslari_uygula(
                    b, curated_by_kaynak.get(b.kaynak_id), BesinAliasModel)
        except Exception:
            pass

    stats = {'toplam': len(records), 'yeni': created,
             'guncellenen': updated, 'degismeyen': unchanged}
    if log:
        prefix = "Besin import dry-run" if dry_run else "Besin import tamam"
        log(f"{prefix}: {stats}")
    return stats
