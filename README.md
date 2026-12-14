<div align="center">

<img src="docs/logo.png" alt="FitRehber" width="380">

### Türkçe konuşanlar için açık kaynak fitness ve beslenme platformu

Web sitesi, REST API ve Flutter mobil uygulama — tek repoda, tek komutla ayağa kalkar.

[![CI](https://github.com/NyancatGo/fitrehber/actions/workflows/ci.yml/badge.svg)](https://github.com/NyancatGo/fitrehber/actions/workflows/ci.yml)
[![Sürüm](https://img.shields.io/github/v/release/NyancatGo/fitrehber?label=s%C3%BCr%C3%BCm)](https://github.com/NyancatGo/fitrehber/releases)
[![Lisans: MIT](https://img.shields.io/badge/lisans-MIT-blue.svg)](LICENSE)
![Testler](https://img.shields.io/badge/testler-790%2B-2ea44f)
![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![Django](https://img.shields.io/badge/Django-5.2-092E20?logo=django&logoColor=white)
![Flutter](https://img.shields.io/badge/Flutter-stable-02569B?logo=flutter&logoColor=white)
[![PR'lar açık](https://img.shields.io/badge/PR-hoş%20geldin-ff69b4.svg)](CONTRIBUTING.md)

[**Canlı site**](https://fitrehber.com.tr) · [**60 saniyede dene**](#-60-saniyede-dene) · [Mimari](#️-mimari) · [Katkı](#-katkı) · [Yol haritası](#️-yol-haritası) · [English](#-english)

<br>

<img src="docs/screenshots/web-anasayfa.png" alt="FitRehber web ana sayfa" width="900">

</div>

---

## Neden FitRehber?

Popüler kalori uygulamalarının çoğu İngilizce veriyle çalışır. "Mercimek çorbası", "1 su bardağı ayran" ya da "2 dilim tam buğday ekmeği" yazdığında ya hiçbir şey bulamazsın ya da yanlış porsiyonla yanlış kalori görürsün.

**FitRehber bu boşluğu kapatmak için yazıldı:** Türkçe besin veritabanı, ev ölçüsü porsiyonlar, Türkçe karakterleri doğru anlayan arama, bilimsel içerikler ve bir topluluk forumu; hepsi açık kaynak, hepsi tek repoda.

## ✨ Öne çıkanlar

| | |
| --- | --- |
| 🥗 **Türkçe besin veritabanı** | 4.000+ besin: ev yemekleri, markalı ürünler ve temel gıdalar. "Yemek kaşığı", "su bardağı", "dilim" gibi ev ölçüleri, kalite puanı ve kaynak takibi (Open Food Facts, USDA). |
| 📊 **Beslenme takibi** | Mifflin-St Jeor ile günlük kalori, makro ve su hedefi; öğün kaydı, öğün kopyalama, son kullanılan besinler ve günlük özet. |
| 💬 **İçerik ve topluluk** | Blog yazıları, forum soruları, iç içe yorumlar, beğeni ve kaydetme, rozetler, yetki bazlı moderasyon paneli. |
| 📱 **Mobil uygulama** | Flutter + Riverpod. JWT oturumu, Google ile giriş (OAuth 2.0 + PKCE), barkod okuyucu, yerel besin önbelleği. |
| 🤖 **AI asistan** | Kullanıcının profil bağlamıyla kişiselleştirilmiş Türkçe fitness ve beslenme cevapları, günlük kullanım limitiyle. |
| 🛡️ **Güvenlik odaklı** | Hız sınırlama, HTML temizleme, CSP ve güvenlik başlıkları, e-posta doğrulama; her PR'da `check --deploy` kapısı. |
| ✅ **Test kültürü** | Web, API ve mobilde 790+ otomatik test. Her PR'da CI, eksik migration kontrolü ve Docker demo testi. |

## 📸 Ekran görüntüleri

<table>
  <tr>
    <td align="center" width="50%"><img src="docs/screenshots/web-beslenme.png" alt="Beslenme takibi"><br><sub><b>Beslenme takibi:</b> günlük hedef, makrolar ve öğünler</sub></td>
    <td align="center" width="50%"><img src="docs/screenshots/web-forum.png" alt="Topluluk forumu"><br><sub><b>Topluluk:</b> forum soruları ve cevaplar</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/web-kalori-hesaplama.png" alt="Kalori hesaplayıcı"><br><sub><b>Kalori hesaplayıcı:</b> kayıt olmadan kullanılabilir</sub></td>
    <td align="center"><img src="docs/screenshots/mobil-acilis.png" alt="Flutter mobil uygulama" width="170">&nbsp;&nbsp;<img src="docs/screenshots/web-mobil-beslenme.png" alt="Telefonda beslenme ekranı" width="170"><br><sub><b>Mobil:</b> Flutter uygulaması ve telefonda beslenme ekranı</sub></td>
  </tr>
</table>

<sub>Tüm görüntüler `seed_demo` komutunun ürettiği sahte verilerle çekilmiştir; gerçek kullanıcı verisi içermez. Yeniden çekmek için: [`docs/screenshots`](docs/screenshots).</sub>

## 🚀 60 saniyede dene

Tek gereken [Docker](https://docs.docker.com/get-docker/):

```bash
git clone https://github.com/NyancatGo/fitrehber.git
cd fitrehber
docker compose up --build
```

| Ne | Nerede |
| --- | --- |
| Web sitesi | <http://localhost:8000> |
| REST API | <http://localhost:8001/api/health/> |
| Demo hesap | `demo_uye` / `fitrehber-demo` (yönetici: `demo_admin`) |

İlk açılışta veritabanı kurulur, 4.000+ besin yüklenir ve demo hesap örnek öğünlerle hazırlanır. Demo yalnızca yerel kullanım içindir: SQLite ve `DEBUG=True` ile çalışır, içindeki değerler gerçek sır değildir.

## 🏗️ Mimari

```mermaid
flowchart LR
    U((Kullanıcı)) -->|tarayıcı| W
    M[mobile/<br>Flutter] -->|JWT · REST| A
    M -->|kayıt, şifre sıfırlama| W

    subgraph Sunucu
        W[web/<br>Django 5.2]
        A[api/<br>Django REST Framework]
    end

    W -->|migration'ların sahibi| DB[(MySQL / MariaDB<br>yerelde SQLite)]
    A -->|managed=False modeller| DB
    A --> AI[AI sağlayıcısı]
    W --> G[Google OAuth]
```

Web ve API **aynı veritabanını** paylaşır. Şemanın sahibi `web/`'dir; API modelleri `managed=False` olarak aynı tabloları okur. Bu yüzden şema değişiklikleri tek PR'da, atomik olarak yapılır.

| Klasör | Ne yapar | Teknoloji |
| --- | --- | --- |
| [`web/`](web) | Web sitesi, hesaplar, içerik ve forum, beslenme takibi, yönetim paneli, besin veri hattı | Django 5.2 · allauth · WhiteNoise |
| [`api/`](api) | Mobilin REST API'si: JWT giriş, profil, besin arama ve senkron, öğünler, içerik, AI sohbet | Django REST Framework · SimpleJWT |
| [`mobile/`](mobile) | Android, iOS ve web istemcisi ([ayrıntılı mimari](mobile/README.md)) | Flutter · Riverpod · Dio · go_router |

<details>
<summary><b>Proje yapısı</b></summary>

```text
fitrehber/
├── web/                    # Django sitesi (şemanın sahibi)
│   ├── core/               # ayarlar, URL'ler, middleware
│   └── posts/              # içerik, forum, beslenme, besin verisi, yönetim
│       ├── data/           # Türkçe besin veri setleri (JSON)
│       └── management/     # seed_demo, besin içe aktarma ve kalite komutları
├── api/                    # Django REST Framework API
│   ├── api/                # view, serializer, AI asistan
│   └── fitrehber_api/      # ayarlar
├── mobile/                 # Flutter uygulaması
│   ├── lib/features/       # ana_sayfa, beslenme, forum, asistan, profil...
│   └── lib/shared/         # API istemcisi, oturum, modeller
├── docs/                   # logo, ekran görüntüleri, ilk katkı listesi
└── docker-compose.yml      # tek komutla yerel demo
```

</details>

## 🛠️ Elle kurulum

Docker kullanmak istemezsen Python 3.11+ ve (mobil için) Flutter stable yeterli. MySQL **gerekmez**; yerelde SQLite kullanılır.

<details>
<summary><b>1. Web</b></summary>

```bash
cd web
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
python manage.py migrate           # besin verisi de bu adımda yüklenir
python manage.py createcachetable
python manage.py seed_demo         # sahte demo hesaplar ve içerikler (şifreyi konsola yazar)
python manage.py runserver
```

</details>

<details>
<summary><b>2. API</b></summary>

```bash
cd api
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env               # varsayılan olarak ../web/db.sqlite3 dosyasını okur
python manage.py runserver 8001
```

</details>

<details>
<summary><b>3. Mobil</b></summary>

```bash
cd mobile
flutter pub get
flutter run \
  --dart-define=API_BASE_URL=http://10.0.2.2:8001/api \
  --dart-define=WEB_BASE_URL=http://10.0.2.2:8000
```

`10.0.2.2`, Android emülatöründen bilgisayarın `localhost`'udur. Debug derlemede `--dart-define` verilmezse de bu yerel adresler kullanılır, yani `flutter run` canlı sunucuya dokunmaz; yalnızca release derlemesi canlı sunucuya bağlanır. iOS simülatörü, masaüstü veya web için `localhost` adreslerini `--dart-define` ile ver.

</details>

### Testler

```bash
ruff check .   # Python kod denetimi (pip install ruff)
(cd web    && python manage.py test --settings=core.test_settings)
(cd api    && python manage.py test --settings=fitrehber_api.test_settings)
(cd mobile && flutter analyze && flutter test)
```

CI her PR'da ruff kod denetimini, bu testleri, `check --deploy` güvenlik kontrolünü, eksik migration kontrolünü ve `docker compose up` demosunu çalıştırır.

## 🗺️ Yol haritası

- [x] Web, API ve mobilin tek repoda, temiz geçmişle açık kaynak olması
- [x] Tek komutla Docker demo
- [x] İlk sürüm: [`v0.1.0`](https://github.com/NyancatGo/fitrehber/releases/tag/v0.1.0)
- [ ] `v1.0.0` sürümü ve sürüm notları
- [ ] OpenAPI (Swagger) ile API dokümantasyonu
- [ ] Türkçe besin verisi ve porsiyon çözümleyicinin ayrı bir Python paketi olarak yayımlanması
- [ ] İngilizce arayüz desteği
- [ ] Kısa demo videosu

Fikrin mi var? [Bir issue aç](https://github.com/NyancatGo/fitrehber/issues/new/choose).

## 🤝 Katkı

Her seviyeden katkıya açığız; kod bilmeden de katkı verebilirsin:

- 🍎 **Besin verisi:** Yanlış kalori, eksik porsiyon ya da yazım hatası gördüysen "Besin verisi düzeltmesi" şablonuyla issue açman yeterli.
- 🌱 **İlk katkın mı?** [docs/ILK_KATKI.md](docs/ILK_KATKI.md)'deki başlangıç işlerine ve `good first issue` etiketine bak.
- 🧑‍💻 **Kod:** Kurulum, kod stili ve PR süreci [CONTRIBUTING.md](CONTRIBUTING.md)'de.

Topluluğumuz [Davranış Kuralları](CODE_OF_CONDUCT.md)'na uyar. Güvenlik açıklarını lütfen herkese açık issue yerine [SECURITY.md](SECURITY.md)'deki yolla bildir.

## 📄 Lisans

Kod [MIT](LICENSE) lisanslıdır; dilediğin gibi kullanabilir, değiştirebilir ve dağıtabilirsin. Besin verilerinin bir kısmı Open Food Facts (ODbL) ve USDA'dan türetilmiştir; ayrıntılar [NOTICE.md](NOTICE.md)'de.

---

## 🌍 English

**FitRehber** ("Fit Guide") is an open-source fitness and nutrition platform built for Turkish speakers. Mainstream calorie apps rely on English data, so Turkish dishes and household portions ("1 su bardağı", "1 dilim") are missing or wrong. FitRehber fixes that with a Turkish food database, Turkish-aware search and a community around evidence-based training and nutrition.

**What's inside this monorepo**

- `web/`: Django 5.2 website with articles, a community forum, a Turkish food database (4,000+ foods with household portions and quality scores), a calorie and macro calculator, meal logging and a moderation panel. It owns the database schema.
- `api/`: Django REST Framework API for the mobile app: JWT auth, profile, food search and sync, meals, content and an AI assistant.
- `mobile/`: Flutter app (Riverpod, Dio, go_router) with Google sign-in (OAuth 2.0 + PKCE), barcode scanning and a local food cache.

**Try it in 60 seconds**

```bash
git clone https://github.com/NyancatGo/fitrehber.git && cd fitrehber
docker compose up --build
# Web: http://localhost:8000   API: http://localhost:8001/api/health/
# Demo login: demo_uye / fitrehber-demo
```

790+ automated tests, `check --deploy`, a missing-migration check and a Docker smoke test run on every pull request. Contributions in English or Turkish are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md) and the [good first issues](https://github.com/NyancatGo/fitrehber/labels/good%20first%20issue) (every starter issue has a short English summary).

Code is MIT-licensed. Part of the food data is derived from Open Food Facts (ODbL) and USDA; see [NOTICE.md](NOTICE.md).

<div align="center">
<br>
<sub>FitRehber'i faydalı bulduysan bir ⭐ vermen projenin daha çok kişiye ulaşmasına yardım eder.</sub>
</div>
