# Katkı rehberi / Contributing

FitRehber'e katkı vermeyi düşündüğün için teşekkürler! Türkçe veya İngilizce yazabilirsin.

## Nereden başlamalı?

- [docs/ILK_KATKI.md](docs/ILK_KATKI.md)'de ve `good first issue` etiketli issue'larda yeni başlayanlar için seçilmiş işler var.
- Büyük bir değişiklik düşünüyorsan önce bir issue açıp fikri konuşalım; boşa emek gitmesin.
- Besin verisi düzeltmeleri (yanlış kalori, eksik porsiyon, yazım hatası) çok değerli ve kod bilgisi gerektirmez: "Besin verisi düzeltmesi" şablonuyla issue açman yeterli.

## Geliştirme ortamı

En hızlı yol Docker: `docker compose up --build` (ayrıntılar kök [README](README.md)'de). Docker olmadan:

1. Repoyu fork'la ve klonla.
2. `web/` ve `api/` için `.env.example` dosyasını `.env` olarak kopyala (yerelde SQLite yeterli).
3. `python manage.py migrate && python manage.py seed_demo` ile sahte demo verisi oluştur.

**Gerçek kullanıcı verisi, şifre veya API anahtarı asla commit'lenmez.** `.env` dosyaları `.gitignore`'dadır.

## Değişiklik yaparken

- Bir dal aç: `git checkout -b duzeltme/kisa-aciklama`
- Model değiştirdiysen `web/` içinde migration üret: `python manage.py makemigrations` (API modelleri `managed=False`'tur, migration üretmez).
- Davranış değiştiren her değişikliğe test ekle.
- Göndermeden önce ilgili testleri çalıştır:

```bash
ruff check .   # Python kod denetimi (pip install ruff)
(cd web && python manage.py test --settings=core.test_settings)
(cd api && python manage.py test --settings=fitrehber_api.test_settings)
(cd mobile && flutter analyze && flutter test)
```

## Commit ve PR

- Commit mesajları kısa ve açıklayıcı olsun; [Conventional Commits](https://www.conventionalcommits.org/) tercih edilir (`feat:`, `fix:`, `docs:`, `test:`...).
- PR açıklamasında neyin değiştiğini ve nasıl test ettiğini yaz; arayüz değişikliğinde ekran görüntüsü ekle.
- CI (ruff kod denetimi, testler, `check --deploy`, eksik migration kontrolü, `flutter analyze`) yeşil olmadan PR birleştirilmez.

## Kod stili

- Python: PEP 8; mevcut dosyadaki adlandırmaya uy (proje Türkçe alan adları kullanır: `baslik`, `yazar`, `kategori`).
- Dart: `flutter analyze` uyarısız olmalı; uygulamaya ait sınıf ve dosya adları Türkçedir.

## Davranış kuralları

Bu projeye katılan herkes [Davranış Kuralları](CODE_OF_CONDUCT.md)'na uyar. Kısaca: saygılı ol, yapıcı ol, kimsenin bedenini veya beslenmesini aşağılama.
