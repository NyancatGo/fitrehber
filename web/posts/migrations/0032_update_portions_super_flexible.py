from django.db import migrations


def seed_detailed_portions(apps, schema_editor):
    Besin = apps.get_model('posts', 'Besin')
    BesinPorsiyon = apps.get_model('posts', 'BesinPorsiyon')
    from decimal import Decimal
    import re

    # 1. Clear old portions to avoid duplicates and replace with the rich set
    BesinPorsiyon.objects.all().delete()

    # Matches packaging size (e.g. 500g, 330ml, 1.5 lt, 1 l, etc.)
    size_pattern = re.compile(r'\b(\d+(?:[.,]\d+)?)\s*(g|gr|gram|ml|mililitre|cl|lt|l|litre)\b', re.IGNORECASE)
    portions_to_create = []

    for b in Besin.objects.all():
        name_lower = b.isim.lower()
        portions = []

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

        # 1. Yumurta
        if 'yumurta' in name_lower:
            portions = [
                ('Adet (Küçük - S)', Decimal('48.0')),
                ('Adet (Orta - M)', Decimal('58.0')),
                ('Adet (Büyük - L)', Decimal('68.0')),
                ('Adet (Çok Büyük - XL)', Decimal('75.0')),
                ('Adet (Standart)', Decimal('55.0')),
                ('Yumurta Beyazı (1 adet)', Decimal('33.0')),
                ('Yumurta Sarısı (1 adet)', Decimal('17.0')),
            ]
        # 2. Muz (No S/M/L sizes as requested)
        elif 'muz' in name_lower and 'havuç' not in name_lower and 'meyve' not in name_lower:
            portions = [
                ('Adet', Decimal('120.0')),
                ('Yarım', Decimal('60.0')),
                ('Su Bardağı (Dilimlenmiş)', Decimal('150.0')),
                ('Yemek Kaşığı (Ezilmiş)', Decimal('15.0')),
                ('Porsiyon', Decimal('100.0')),
            ]
        # 3. Kivi, Avokado, Mango, Hindistan Cevizi
        elif 'avokado' in name_lower:
            portions = [
                ('Adet', Decimal('150.0')),
                ('Yarım', Decimal('75.0')),
                ('Yemek Kaşığı (Ezilmiş)', Decimal('15.0')),
            ]
        elif 'kivi' in name_lower:
            portions = [
                ('Adet', Decimal('75.0')),
                ('Yarım', Decimal('37.5')),
            ]
        elif 'mango' in name_lower:
            portions = [
                ('Adet', Decimal('200.0')),
                ('Dilim', Decimal('50.0')),
            ]
        # 4. Large fruits (elma, armut, portakal, şeftali, nar, ayva, limon, greyfurt)
        elif any(kw in name_lower for kw in ['elma', 'armut', 'armud', 'portakal', 'şeftali', 'nar', 'ayva', 'limon', 'greyfurt']) and not any(x in name_lower for x in ['sirke', 'suyu', 'aromalı', 'kabuğu', 'çiçeği']):
            g_med = Decimal('150.0')
            if 'elma' in name_lower:
                g_med = Decimal('150.0')
            elif 'armut' in name_lower or 'armud' in name_lower:
                g_med = Decimal('160.0')
            elif 'portakal' in name_lower:
                g_med = Decimal('180.0')
            elif 'şeftali' in name_lower:
                g_med = Decimal('150.0')
            elif 'nar' in name_lower:
                g_med = Decimal('280.0')
            elif 'ayva' in name_lower:
                g_med = Decimal('250.0')
            elif 'limon' in name_lower:
                g_med = Decimal('80.0')
            elif 'greyfurt' in name_lower:
                g_med = Decimal('250.0')

            portions = [
                ('Adet (Küçük Boy)', g_med * Decimal('0.7')),
                ('Adet (Orta Boy)', g_med),
                ('Adet (Büyük Boy)', g_med * Decimal('1.3')),
                ('Dilim', g_med * Decimal('0.2')),
                ('Porsiyon', Decimal('120.0')),
            ]
        # 5. Small fruits (çilek, kiraz, vişne, erik, kayısı, incir, mandalina, karadut, böğürtlen, ahududu, yaban mersini, goji berry, hurma, kestane, üzüm)
        elif any(kw in name_lower for kw in ['çilek', 'çileğ', 'kiraz', 'vişne', 'erik', 'kayısı', 'incir', 'mandalina', 'karadut', 'böğürtlen', 'ahududu', 'yaban mersini', 'goji berry', 'hurma', 'üzüm', 'kestane']) and not any(x in name_lower for x in ['sirke', 'suyu', 'reçel', 'marmelat', 'aromalı']):
            g_unit = Decimal('10.0')
            if 'çilek' in name_lower or 'çileğ' in name_lower:
                g_unit = Decimal('12.0')
            elif 'kiraz' in name_lower or 'vişne' in name_lower:
                g_unit = Decimal('8.0')
            elif 'erik' in name_lower:
                g_unit = Decimal('20.0')
            elif 'kayısı' in name_lower:
                g_unit = Decimal('25.0')
            elif 'incir' in name_lower:
                g_unit = Decimal('40.0')
            elif 'mandalina' in name_lower:
                g_unit = Decimal('75.0')
            elif 'hurma' in name_lower:
                g_unit = Decimal('10.0')
            elif 'yaban mersini' in name_lower or 'blueberries' in name_lower:
                g_unit = Decimal('1.5')
            elif 'üzüm' in name_lower:
                g_unit = Decimal('5.0')
            elif 'kestane' in name_lower:
                g_unit = Decimal('15.0')

            portions = [
                ('Adet', g_unit),
                ('Kase', Decimal('150.0')),
                ('Su Bardağı', Decimal('140.0')),
                ('Porsiyon', Decimal('100.0')),
            ]
            if 'üzüm' in name_lower:
                portions.extend([
                    ('Salkım (Küçük)', Decimal('50.0')),
                    ('Salkım (Büyük)', Decimal('150.0')),
                ])
        # 6. Karpuz, Kavun, Ananas
        elif any(kw in name_lower for kw in ['karpuz', 'kavun', 'ananas']):
            g_slice = Decimal('150.0') if 'karpuz' in name_lower else (Decimal('120.0') if 'kavun' in name_lower else Decimal('80.0'))
            portions = [
                ('Dilim', g_slice),
                ('Kase (Küp Doğranmış)', Decimal('150.0')),
                ('Porsiyon', Decimal('200.0')),
            ]
        # 7. Çorba
        elif 'çorba' in name_lower:
            portions = [
                ('Kase', Decimal('250.0')),
                ('Kepçe', Decimal('150.0')),
                ('Porsiyon', Decimal('300.0')),
            ]
        # 8. Ekmek/Lavaş/Pide/Simit/Poğaça/Açma/Yufka/Börek/Kruvasan
        elif any(kw in name_lower for kw in ['ekmek', 'ekmeğ', 'lavaş', 'pide', 'simit', 'poğaça', 'açma', 'tost', 'sandviç', 'yufka', 'börek', 'kruvasan', 'tortilla']) and 'kırıntı' not in name_lower and 'un' not in name_lower:
            if 'lavaş' in name_lower or 'tortilla' in name_lower:
                portions = [
                    ('Adet/Yaprak', Decimal('60.0')),
                    ('Yarım Yaprak', Decimal('30.0')),
                ]
            elif 'pide' in name_lower:
                portions = [
                    ('Dilim', Decimal('30.0')),
                    ('Porsiyon (1/8 Pide)', Decimal('45.0')),
                    ('Adet', Decimal('350.0')),
                ]
            elif 'simit' in name_lower:
                portions = [
                    ('Adet', Decimal('100.0')),
                    ('Yarım', Decimal('50.0')),
                    ('Çeyrek', Decimal('25.0')),
                ]
            elif 'poğaça' in name_lower or 'açma' in name_lower or 'kruvasan' in name_lower:
                portions = [
                    ('Adet', Decimal('80.0')),
                ]
            elif 'tost' in name_lower:
                portions = [
                    ('Dilim', Decimal('30.0')),
                    ('Adet (Bütün)', Decimal('120.0')),
                ]
            elif 'sandviç' in name_lower:
                portions = [
                    ('Adet', Decimal('150.0')),
                ]
            elif 'yufka' in name_lower:
                portions = [
                    ('Yaprak', Decimal('150.0')),
                ]
            elif 'börek' in name_lower:
                portions = [
                    ('Porsiyon', Decimal('150.0')),
                    ('Dilim', Decimal('75.0')),
                    ('Adet (Sigara/Kalem)', Decimal('15.0')),
                ]
            else:
                portions = [
                    ('Dilim', Decimal('25.0')),
                    ('Adet (Bütün)', Decimal('250.0')),
                ]
        # 9. Süt, Yoğurt, Ayran, Kefir, Süt alternatifleri (soya, badem, yulaf vb.)
        elif any(kw in name_lower for kw in ['süt', 'yoğurt', 'yoğurd', 'ayran', 'kefir', 'krema']) and not any(x in name_lower for x in ['peynir', 'toz', 'yağ', 'tatlı', 'çikolata', 'dondurma']):
            if 'yoğurt' in name_lower or 'yoğurd' in name_lower:
                g_kase = Decimal('150.0') if 'süzme' in name_lower else Decimal('200.0')
                portions = [
                    ('Yemek Kaşığı', Decimal('25.0')),
                    ('Kase', g_kase),
                    ('Porsiyon', Decimal('200.0')),
                ]
            elif 'krema' in name_lower:
                portions = [
                    ('Yemek Kaşığı', Decimal('15.0')),
                    ('Tatlı Kaşığı', Decimal('5.0')),
                    ('Kutu (200 ml)', Decimal('200.0')),
                ]
            else:
                portions = [
                    ('Su Bardağı', Decimal('200.0')),
                    ('Çay Bardağı', Decimal('100.0')),
                    ('Yemek Kaşığı', Decimal('15.0')),
                    ('Porsiyon', Decimal('200.0')),
                ]
        # 10. Supplements
        elif any(kw in name_lower for kw in ['protein tozu', 'whey', 'protein powder', 'creatine', 'kreatin', 'glutamin', 'pre-workout', 'bcaa', 'supplement']):
            g_scoop = Decimal('30.0')
            if any(x in name_lower for x in ['creatine', 'kreatin', 'glutamin']):
                g_scoop = Decimal('5.0')
            elif any(x in name_lower for x in ['pre-workout', 'bcaa']):
                g_scoop = Decimal('10.0')

            portions = [
                ('Ölçek (Scoop)', g_scoop),
                ('Porsiyon', g_scoop),
            ]
            if g_scoop >= Decimal('30.0'):
                portions.append(('Yemek Kaşığı', Decimal('10.0')))
        # 11. Tahıllar ve Bakliyatlar (Oats, Rice, Bulgur, Pasta, Noodles, Mercimek, Nohut, Fasulye, vb.)
        elif any(kw in name_lower for kw in ['yulaf', 'pirinç', 'bulgur', 'makarna', 'kinoa', 'mercimek', 'mercimeğ', 'nohut', 'fasulye', 'bakla', 'erişte', 'kuskus', 'mantı', 'bezelye', 'barbunya']) and 'un' not in name_lower and 'çorba' not in name_lower:
            if 'yulaf' in name_lower:
                portions = [
                    ('Yemek Kaşığı', Decimal('10.0')),
                    ('Su Bardağı', Decimal('90.0')),
                    ('Porsiyon', Decimal('40.0')),
                ]
            elif any(x in name_lower for x in ['pilav', 'makarna', 'pişmiş', 'haşlanmış', 'erişte', 'mantı', 'yemek', 'yemeğ']):
                portions = [
                    ('Yemek Kaşığı', Decimal('25.0')),
                    ('Servis Kaşığı', Decimal('50.0')),
                    ('Su Bardağı', Decimal('140.0')),
                    ('Porsiyon', Decimal('150.0')),
                ]
            else: # dry grains
                portions = [
                    ('Yemek Kaşığı', Decimal('15.0')),
                    ('Su Bardağı', Decimal('180.0')),
                    ('Çay Bardağı', Decimal('90.0')),
                ]
        # 12. Sürülebilir / Bal / Pekmez / Reçel / Tahin / Ezmeler / Soslar
        elif any(kw in name_lower for kw in ['bal', 'pekmez', 'tahin', 'fıstık ezmesi', 'fındık ezmesi', 'kakaolu krema', 'çikolata ezmesi', 'reçel', 'marmelat', 'ezme', 'mayonez', 'ketçap', 'hardal', 'humus', 'sos']):
            g_tb = Decimal('20.0') if 'bal' in name_lower else Decimal('15.0')
            portions = [
                ('Yemek Kaşığı', g_tb),
                ('Tatlı Kaşığı', Decimal('8.0')),
                ('Çay Kaşığı', Decimal('4.0')),
            ]
        # 13. Yağlar (Sıvı yağlar, tereyağ vb.)
        elif 'yağ' in name_lower and not any(kw in name_lower for kw in ['hindistan', 'fıstık', 'fındık', 'kakao', 'ezme', 'sütü', 'krema']):
            portions = [
                ('Yemek Kaşığı', Decimal('13.0')),
                ('Tatlı Kaşığı', Decimal('5.0')),
                ('Çay Kaşığı', Decimal('2.5')),
            ]
            if 'tereyağ' in name_lower:
                portions.append(('Küçük Paket (Otel Boy)', Decimal('10.0')))
        # 14. Kuruyemişler, çekirdekler ve zeytin
        elif any(kw in name_lower for kw in ['ceviz', 'badem', 'fındık', 'fındığ', 'fıstık', 'fıstığ', 'kaju', 'zeytin', 'leblebi', 'çekirdek', 'kabak çekirdeğ', 'ayçekirdeğ']) and 'ezme' not in name_lower and 'yağ' not in name_lower and 'sütü' not in name_lower:
            g_unit = Decimal('1.0')
            if 'ceviz' in name_lower:
                g_unit = Decimal('5.0')
            elif 'badem' in name_lower:
                g_unit = Decimal('1.2')
            elif 'fındık' in name_lower or 'fındığ' in name_lower:
                g_unit = Decimal('1.0')
            elif 'fıstık' in name_lower or 'fıstığ' in name_lower:
                g_unit = Decimal('0.8')
            elif 'kaju' in name_lower:
                g_unit = Decimal('1.5')
            elif 'zeytin' in name_lower:
                g_unit = Decimal('5.0')
            elif 'leblebi' in name_lower:
                g_unit = Decimal('0.5')
            elif 'çekirdek' in name_lower:
                g_unit = Decimal('0.2')

            portions = [
                ('Adet', g_unit),
                ('Avuç', Decimal('20.0')),
                ('Yemek Kaşığı', Decimal('12.0')),
            ]
            if 'zeytin' in name_lower:
                portions.append(('Porsiyon (5 Adet)', Decimal('25.0')))
        # 15. Unlar / Şeker / Toz maddeler
        elif any(kw in name_lower for kw in ['un', 'unu', 'nişasta', 'kakao', 'pudra şekeri', 'toz şeker', 'şeker', 'irmik', 'tuz']):
            portions = [
                ('Yemek Kaşığı', Decimal('10.0')),
                ('Su Bardağı', Decimal('110.0')),
                ('Tatlı Kaşığı', Decimal('5.0')),
                ('Çay Kaşığı', Decimal('2.5')),
            ]
        # 16. Peynirler
        elif 'peynir' in name_lower:
            g_slice = Decimal('30.0')
            if 'kaşar' in name_lower or 'süzme' in name_lower:
                g_slice = Decimal('20.0')
            portions = [
                ('Dilim', g_slice),
                ('Kalıp (Küçük Boy)', Decimal('150.0')),
                ('Kalıp (Büyük Boy)', Decimal('500.0')),
            ]
            if 'kaşar' in name_lower or 'rende' in name_lower:
                portions.append(('Yemek Kaşığı (Rendelenmiş)', Decimal('6.0')))
            elif any(x in name_lower for x in ['labne', 'krem', 'sürülebilir', 'tulum', 'lor']):
                portions.extend([
                    ('Yemek Kaşığı', Decimal('15.0')),
                    ('Tatlı Kaşığı', Decimal('7.0')),
                ])
        # 17. Köfteler / Burgerler / Falafel / Nuggets / Schnitzels
        elif any(kw in name_lower for kw in ['köfte', 'burger', 'hamburger', 'falafel', 'nugget', 'şinitzel', 'schnitzel']):
            g_unit = Decimal('20.0')
            if 'burger' in name_lower or 'hamburger' in name_lower:
                g_unit = Decimal('120.0')
            elif 'şinitzel' in name_lower or 'schnitzel' in name_lower:
                g_unit = Decimal('100.0')
            elif 'nugget' in name_lower:
                g_unit = Decimal('20.0')
            elif 'falafel' in name_lower:
                g_unit = Decimal('15.0')

            portions = [
                ('Adet', g_unit),
                ('Porsiyon', Decimal('120.0')),
            ]
        # 18. Et, Tavuk, Balık, Salam, Sosis, Sucuk, Jambon, Pastırma
        elif any(kw in name_lower for kw in ['tavuk', 'tavuğ', 'biftek', 'antrikot', 'pirzola', 'baget', 'but', 'göğsü', 'ton balığı', 'balık', 'balığ', 'levrek', 'somon', 'mezgit', 'hamsi', 'istavrit', 'salam', 'sosis', 'sucuk', 'sucuğ', 'jambon', 'hindi', 'kıyma', 'dana', 'kuzu', 'ciğer', 'karides', 'kalamar', 'midye', 'bonfile', 'kuşbaşı', 'pastırma', 'et ']) and not any(x in name_lower for x in ['suyu', 'bulyon', 'çorba']):
            if 'baget' in name_lower:
                portions = [
                    ('Adet (Baget)', Decimal('100.0')),
                    ('Porsiyon', Decimal('200.0')),
                ]
            elif 'but' in name_lower:
                portions = [
                    ('Adet (But)', Decimal('150.0')),
                    ('Porsiyon', Decimal('250.0')),
                ]
            elif 'kanat' in name_lower:
                portions = [
                    ('Adet (Kanat)', Decimal('30.0')),
                    ('Porsiyon (6 Adet)', Decimal('180.0')),
                ]
            elif 'sucuk' in name_lower or 'sucuğ' in name_lower or 'salam' in name_lower or 'sosis' in name_lower or 'jambon' in name_lower or 'pastırma' in name_lower:
                g_slice = Decimal('8.0')
                if 'pastırma' in name_lower:
                    g_slice = Decimal('5.0')
                elif 'jambon' in name_lower:
                    g_slice = Decimal('15.0')
                elif 'sosis' in name_lower:
                    g_slice = Decimal('30.0')
                portions = [
                    ('Dilim', g_slice),
                    ('Adet', g_slice if 'sosis' not in name_lower else Decimal('30.0')),
                ]
            elif 'ton balığı' in name_lower:
                portions = [
                    ('Kutu (Küçük Boy)', Decimal('80.0')),
                    ('Kutu (Büyük Boy)', Decimal('160.0')),
                ]
            else:
                portions = [
                    ('Porsiyon', Decimal('150.0')),
                    ('Dilim/Adet', Decimal('150.0')),
                ]
        # 19. Sebzeler (Large/Medium)
        elif any(kw in name_lower for kw in ['domates', 'salatalık', 'soğan', 'patates', 'havuç', 'kabak', 'patlıcan', 'biber', 'brokoli', 'lahana', 'bamya', 'mantar', 'kereviz', 'enginar', 'pırasa', 'ıspanak', 'karnabahar']) and not any(x in name_lower for x in ['çorba', 'cips', 'turşusu', 'sos', 'pul', 'toz', 'salça', 'salçası', 'baharat', 'kurutulmuş', 'kuru']):
            g_med = Decimal('110.0')
            if 'patates' in name_lower or 'havuç' in name_lower:
                g_med = Decimal('150.0')
            elif 'salatalık' in name_lower:
                g_med = Decimal('120.0')
            elif 'domates' in name_lower or 'kabak' in name_lower or 'patlıcan' in name_lower:
                g_med = Decimal('150.0')
            elif 'enginar' in name_lower:
                g_med = Decimal('120.0')

            if 'mantar' in name_lower:
                portions = [
                    ('Adet', Decimal('15.0')),
                    ('Kase', Decimal('100.0')),
                    ('Su Bardağı (Doğranmış)', Decimal('70.0')),
                ]
            elif 'brokoli' in name_lower or 'karnabahar' in name_lower:
                portions = [
                    ('Çiçek (Küçük)', Decimal('10.0')),
                    ('Çiçek (Büyük)', Decimal('35.0')),
                    ('Su Bardağı (Doğranmış)', Decimal('90.0')),
                    ('Porsiyon', Decimal('150.0')),
                ]
            else:
                portions = [
                    ('Adet (Küçük Boy)', g_med * Decimal('0.7')),
                    ('Adet (Orta Boy)', g_med),
                    ('Adet (Büyük Boy)', g_med * Decimal('1.3')),
                    ('Porsiyon', Decimal('150.0')),
                ]
        # 20. Sarımsak
        elif 'sarımsak' in name_lower:
            portions = [
                ('Diş', Decimal('3.0')),
                ('Baş (Bütün)', Decimal('40.0')),
            ]
        # 21. Yeşillikler
        elif any(kw in name_lower for kw in ['marul', 'maydanoz', 'roka', 'nane', 'dereotu', 'tere', 'fesleğen', 'maydanoz']):
            portions = [
                ('Demet', Decimal('150.0')),
                ('Porsiyon', Decimal('50.0')),
            ]
            if 'marul' in name_lower:
                portions.append(('Yaprak', Decimal('10.0')))
        # 22. Bisküvi, Çikolata, Atıştırmalıklar, Barlar
        elif any(kw in name_lower for kw in ['bisküvi', 'kraker', 'gofret', 'kek', 'çikolata', 'cips', 'halley', 'gofreti', 'keki', 'barı', 'kurabiye', 'lokum', 'şekerleme']):
            g_unit = Decimal('6.0')
            if 'çikolata' in name_lower:
                g_unit = Decimal('5.0')
            elif 'bebe bisküvi' in name_lower:
                g_unit = Decimal('2.5')
            elif 'kurabiye' in name_lower:
                g_unit = Decimal('20.0')
            elif 'bar' in name_lower:
                g_unit = Decimal('40.0')

            portions = [
                ('Adet', g_unit),
                ('Paket (Standart)', Decimal('80.0')),
            ]
            if 'çikolata' in name_lower:
                portions.append(('Tablet (Bütün)', Decimal('80.0')))
        # 23. Meals / Fast food (pizza, lahmacun, dürüm, kumpir, döner, vb.)
        elif any(kw in name_lower for kw in ['pizza', 'lahmacun', 'dürüm', 'kumpir', 'makarna', 'pilav', 'mantı', 'döner', 'kebap', 'yemek', 'yemeğ']):
            if 'pizza' in name_lower:
                portions = [
                    ('Dilim', Decimal('100.0')),
                    ('Adet (Bütün - Orta)', Decimal('400.0')),
                ]
            elif 'lahmacun' in name_lower:
                portions = [
                    ('Adet', Decimal('120.0')),
                ]
            elif 'dürüm' in name_lower:
                portions = [
                    ('Adet', Decimal('250.0')),
                ]
            elif 'kumpir' in name_lower:
                portions = [
                    ('Adet', Decimal('400.0')),
                ]
            else:
                portions = [
                    ('Porsiyon', Decimal('200.0')),
                ]
        # 24. İçecekler
        elif any(kw in name_lower for kw in ['soda', 'kola', 'cola', 'fanta', 'gazoz', 'kahve', 'çay', 'bira', 'şarap', 'rakı', 'viski', 'votka', 'likör', 'meyve suyu', 'salep', 'sıcak çikolata', 'su ']) and not any(x in name_lower for x in ['kek', 'pasta', 'reçel', 'tatlı']):
            portions = [
                ('Su Bardağı', Decimal('200.0')),
                ('Cam Şişe', Decimal('250.0')),
                ('Kutu (330 ml)', Decimal('330.0')),
            ]
            if 'çay' in name_lower or 'kahve' in name_lower:
                portions.extend([
                    ('Çay Bardağı', Decimal('100.0')),
                    ('Fincan', Decimal('150.0')),
                    ('Kupa/Mug', Decimal('250.0')),
                ])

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

        # Ensure we don't have duplicate portion names for this food
        seen_names = set()
        for p_name, p_g in portions:
            if p_name in seen_names:
                continue
            seen_names.add(p_name)

            portions_to_create.append(
                BesinPorsiyon(
                    besin=b,
                    isim=p_name,
                    gram_esdegeri=p_g
                )
            )

    BesinPorsiyon.objects.bulk_create(portions_to_create, batch_size=999)


class Migration(migrations.Migration):

    dependencies = [
        ('posts', '0031_besinporsiyon_ogunkaydi_porsiyon'),
    ]

    operations = [
        migrations.RunPython(seed_detailed_portions, migrations.RunPython.noop),
    ]
