# Değişiklik günlüğü

Bu dosya [Keep a Changelog](https://keepachangelog.com/tr-TR/1.1.0/) biçimini ve [Semantic Versioning](https://semver.org/lang/tr/) kurallarını izler.

## [Yayımlanmadı]

### Eklendi

- Web (Django), API (Django REST Framework) ve mobil (Flutter) uygulamalar tek açık kaynak repoda, temiz geçmişle.
- `docker compose up` ile tek komutla yerel demo; `seed_demo` komutuyla sahte demo hesaplar, içerikler ve örnek öğünler.
- Yerel geliştirme için SQLite desteği (`DB_ENGINE=sqlite`).
- MIT lisansı, katkı rehberi, davranış kuralları, güvenlik politikası, issue ve PR şablonları.
- GitHub Actions CI: web, API ve mobil testleri, `check --deploy`, eksik migration kontrolü ve Docker demo testi.
