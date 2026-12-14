# Üçüncü taraf veriler / Third-party data

FitRehber kodu MIT lisanslıdır (bkz. `LICENSE`). Repoda bulunan bazı **besin
verileri** başka kaynaklardan türetilmiştir ve kendi lisanslarına tabidir:

| Dosya | Kaynak | Lisans |
| --- | --- | --- |
| `web/posts/data/foods_brands_tr.json` | [Open Food Facts](https://world.openfoodfacts.org) | [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/) (veritabanı), [DbCL 1.0](https://opendatacommons.org/licenses/dbcl/1-0/) (içerik) |
| USDA FoodData Central'dan içe aktarılan kayıtlar | [USDA FDC](https://fdc.nal.usda.gov) | Kamu malı (CC0 1.0) |
| `web/posts/data/foods_ev_yemekleri.json` ve `web/posts/data/incoming/` | FitRehber'in derlediği değerler; aşağıya bakın | Kod ile aynı (MIT); atıflar kayıtlarda |

Open Food Facts kaynaklı veriyi yeniden dağıtırken ODbL'nin atıf ve
"aynı lisansla paylaş" koşullarına uyulmalıdır.

### Türk ev yemekleri verisi

`foods_ev_yemekleri.json` içindeki değerler FitRehber tarafından derlenmiştir.
Her yemek için birden fazla herkese açık kaynak karşılaştırılmış, değer bu
karşılaştırmayla seçilmiş ve makrolardan hesaplanan enerjiyle doğrulanmıştır.
Karşılaştırılan kaynaklar her kaydın `_kaynaklar` alanında adres ve verdikleri
değerle birlikte listelenir. Başlıcaları:

- [USDA FoodData Central / FNDDS](https://fdc.nal.usda.gov) (kamu malı)
- [TürKomp](https://turkomp.tarimorman.gov.tr) (Ulusal Gıda Kompozisyon Veri Tabanı)
- [FatSecret Türkiye](https://www.fatsecret.com.tr), [Diyetkolik](https://www.diyetkolik.com) ve FitEkran
- kayıtlarda adı geçen diğer bilimsel yayınlar ve tarif siteleri

Bu repo söz konusu sitelerin veritabanlarını içermez; yalnızca karşılaştırma
için tek tek değerlere atıf yapar. `incoming/` klasörü bu karşılaştırmanın ham
kayıtlarıdır ve içe aktarılmaz (bkz. [`web/posts/data/incoming/README.md`](web/posts/data/incoming/README.md)). Bir kaynağın sahibiysen
ve bir kaydın kaldırılmasını istiyorsan lütfen issue aç.

FitRehber code is MIT-licensed. Food data derived from Open Food Facts is
available under the ODbL; USDA FoodData Central data is in the public domain.
Turkish home-dish values (`foods_ev_yemekleri.json`) were compiled by FitRehber
by cross-checking several public sources (USDA FNDDS, TürKomp, FatSecret Türkiye,
Diyetkolik, FitEkran); each record cites the sources it was compared against.
