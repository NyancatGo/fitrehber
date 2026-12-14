# Değişiklik günlüğü

Bu dosya [Keep a Changelog](https://keepachangelog.com/tr-TR/1.1.0/) biçimini ve [Semantic Versioning](https://semver.org/lang/tr/) kurallarını izler.

## [Yayımlanmadı]

### Eklendi

- Sitenin alt bilgisine GitHub reposunun bağlantısı.

## [0.1.0] - 2026-12-14

İlk açık kaynak sürüm.

### Eklendi

- Web (Django), API (Django REST Framework) ve mobil (Flutter) uygulamalar tek açık kaynak repoda, temiz geçmişle.
- `docker compose up` ile tek komutla yerel demo; `seed_demo` komutuyla sahte demo hesaplar, içerikler ve örnek öğünler.
- Yerel geliştirme için SQLite desteği (`DB_ENGINE=sqlite`).
- MIT lisansı, katkı rehberi, davranış kuralları, güvenlik politikası, issue ve PR şablonları.
- GitHub Actions CI: ruff ile Python kod denetimi, web, API ve mobil testleri, `check --deploy`, eksik migration kontrolü ve Docker demo testi.

### Değişti

- Mobil uygulama debug derlemede varsayılan olarak yerel sunucuya (`10.0.2.2`) bağlanır; canlı sunucuya yalnızca release derlemesi bağlanır.
- API'nin Django sürüm aralığı web ile aynı yapıldı (`>=5.2,<6.0`); iki uygulama aynı veritabanını paylaşıyor.
- `NOTICE.md` Türk ev yemekleri verisinin karşılaştırıldığı kaynakları ve `foods_cleaned.json`'ın kaynağını listeliyor.

### Düzeltildi

- README ve CONTRIBUTING'deki test komutları art arda yapıştırıldığında da çalışıyor.
- Eski çoklu repo düzeninden kalan yol ve isim göndermeleri güncellendi.
- `mobile/pubspec.lock` artık git tarafından yok sayılmıyor.
- Kullanılmayan import ve değişkenler temizlendi; dosya ortasındaki import'lar başa taşındı.

[Yayımlanmadı]: https://github.com/NyancatGo/fitrehber/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/NyancatGo/fitrehber/releases/tag/v0.1.0
