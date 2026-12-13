# İlk katkı için başlangıç işleri

Bu liste, projeye ilk kez katkı verecekler için seçilmiş küçük ve net işlerdir. Birini almak istersen ilgili issue'ya yorum yaz (issue yoksa aç) ve [CONTRIBUTING.md](../CONTRIBUTING.md)'deki adımları izle.

| # | İş | Alan | Zorluk |
| --- | --- | --- | --- |
| 1 | Şüpheli besin kayıtlarını ambalajla karşılaştır | Veri | Kolay, kod gerekmez |
| 2 | `audit_besinler` çıktısında Türkçe karakterleri okunur göster | web | Kolay |
| 3 | `flutter analyze`'ın "deprecated" bilgi notlarını temizle | mobile | Kolay |
| 4 | API için OpenAPI (Swagger) dokümantasyonu ekle | api | Orta |
| 5 | `html` paket sabitlemesini kaldırmanın yolunu bul | mobile | Orta |
| 6 | Kalori hesaplayıcıya İngilizce arayüz metinleri ekle | web | Orta |

---

### 1. Şüpheli besin kayıtlarını ambalajla karşılaştır

`python manage.py audit_besinler --source db` komutu, kalori ve makro değerleri birbiriyle çelişen birkaç markalı ürünü `manual_review_required_macro_energy` ve `possible_polyol_energy` olarak işaretliyor. Elinde ürünün ambalajı veya güvenilir bir kaynağı varsa doğru değerleri "Besin verisi düzeltmesi" şablonuyla bildirebilirsin.

### 2. `audit_besinler` çıktısında Türkçe karakterleri okunur göster

`web/posts/besin_quality.py` içindeki `_safe_display`, Windows konsollarında çökmemek için tüm metni ASCII'ye çeviriyor; bu yüzden "Ayta\xe7" gibi çıktılar görülüyor. Konsol UTF-8 destekliyorsa metni olduğu gibi yaz, desteklemiyorsa bugünkü davranışa dön. Bir test ekle.

### 3. `flutter analyze`'ın "deprecated" bilgi notlarını temizle

Yeni Flutter sürümleri bazı API'leri kullanımdan kaldırıyor. CI bu bilgi notlarında kırılmıyor (`--no-fatal-infos`), ama temizlenmeleri kodu geleceğe hazırlar. `cd mobile && flutter analyze` çıktısından bir grup seç, düzelt ve testlerin geçtiğini göster.

### 4. API için OpenAPI (Swagger) dokümantasyonu ekle

`api/` içinde [drf-spectacular](https://drf-spectacular.readthedocs.io/) ile `/api/schema/` ve `/api/docs/` uç noktalarını ekle. Yalnızca `DEBUG=True` iken açık olsun veya kimlik doğrulama istesin; production'da herkese açık şema istemiyoruz.

### 5. `html` paket sabitlemesini kaldırmanın yolunu bul

`mobile/pubspec.yaml` içinde `html` paketi `<0.15.7` ile sabit, çünkü 0.15.7 sürümü `flutter_html 3.0.0`'ın kullandığı bir fonksiyonu kaldırdı. `flutter_html`'in daha yeni bir sürümü veya uygun bir alternatif bu sabitlemeyi gereksiz kılıyor mu, araştır.

### 6. Kalori hesaplayıcıya İngilizce arayüz metinleri ekle

İngilizce arayüz yol haritasında. Küçük bir başlangıç olarak `/kalori-hesaplama/` sayfasının metinlerini Django'nun çeviri sistemine (`gettext`) taşı ve İngilizce karşılıklarını ekle.
