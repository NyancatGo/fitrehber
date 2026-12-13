# incoming/ — ham arastirma ciktilari

Bu klasor **import edilmez**. `posts/besin_import.py` icindeki `DATA_FILES`
yalnizca `posts/data/` altindaki kanonik dosyalari okur; buradakiler yalnizca
**kaynak izlenebilirligi** icin saklanir.

## Neden duruyor?

`foods_ev_yemekleri.json` iki bagimsiz arastirma gecisinin ciktisi birlestirilerek
uretildi. Bir besin degeri ileride sorgulandiginda ("bu 178 kcal nereden geldi?")
cevabin ham kaydi burada olsun diye tutuluyor: her kayitta `_kaynaklar` alani
kullanilan URL'leri ve o kaynagin verdigi kalori degerini tasiyor.

## Dosya adlandirmasi

`ev_yemekleri_kaynak_<gecis>_<parti>.json`

`<gecis>` iki bagimsiz arastirma gecisini ayirir (`a` / `b`); bir kaydin hangi
gecisten geldigi kaydin kendi `id` on ekinden de okunur. `<parti>` o gecis
icindeki parti numarasidir — numaralar orijinal calisma sirasini korur, bu
yuzden kaynak A'da 02 yoktur (o parti tamamen elendi).

| Dosya | Gecis | `id` on eki | Kayit | Notu |
|---|---|---|---|---|
| `ev_yemekleri_kaynak_a_01.json` | A | `fr-ev-0001..0008` | 8 | 42 aday atlandi (cok temkinli) |
| `ev_yemekleri_kaynak_a_03.json` | A | `fr-ev-0201..0225` | 25 | Genisletme partisi; mikrobesinlerin cogu NULL |
| `ev_yemekleri_kaynak_b_01.json` | B | `sa-ev-0001..0030` | 30 | 31 yemekten 30'u; Kemalpasa tatlisi atlandi |
| `ev_yemekleri_kaynak_b_02.json` | B | `sa-ev-0101..0138` | 38 | Salata/meze/tatli agirlikli ikinci parti |

## Capraz dogrulama neden onemliydi

Iki gecis 5 yemekte ortusuyordu. Dordu %2-15 icinde uyustu. Biri **%48 ayristi**:

```
Etli Biber Dolmasi:  kaynak A 93 kcal  |  kaynak B 178 kcal
```

Kaynak A'nin degeri FitEkran kaynakliydi. FitEkran; Diyetkolik, dytseydaertas,
haberturk ve ntv ile **ayni veritabanini** kullaniyor ve zeytinyagli/kizartma
yemeklerde yag degerlerini sistematik olarak dusuk veriyor (yaprak sarma icin
1.3 g yag diyor; TurKomp'un uc laboratuvar analizi 7-8 g). Kaynak B'nin 178
degeri TurKomp laboratuvar analizine dayaniyordu ve o kabul edildi.

**Sonuc:** bu klon agindaki siteleri bagimsiz kaynak sayma. Tek basina
kullanilirlarsa uretilen veri sistematik olarak dusuk cikar — ve 4-4-9 enerji
kontrolunden de gecer, yani otomatik denetimle yakalanmaz.

## Bilinen sinir: lif konvansiyonu

Birlesik sette 13 kayit karbonhidrati **lif dahil**, 17'si **lif haric** veriyor.
Kaynagin kendi konvansiyonu bozulmadi (karistirmak 4-4-9'u kirardi). Bunlardan
7'sinde lif degeri NULL oldugu icin net karbonhidrata cevrilemiyor:

> Imam Bayildi, Musakka, Izmir Kofte, Yogurtlu Manti, Adana Kebap,
> Tavuk Sis, Menemen

Kalori etkilenmiyor; yalniz karbonhidrat 0.7-3.7 g/100g sapiyor.
