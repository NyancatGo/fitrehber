# Ekran görüntüleri

Kök README bu klasördeki PNG dosyalarını gösterir. Hepsi `seed_demo` komutunun ürettiği sahte verilerle çekilir; gerçek kullanıcı adı, e-posta veya fotoğraf içermemelidir.

## Yeniden çekmek

En kolay yol: GitHub'da **Actions > Ekran goruntuleri > Run workflow**. İş bitince `ekran-goruntuleri` artifact'ini indirip dosyaları bu klasöre koy.

Yerelde:

```bash
docker compose up --build -d
pip install playwright && python -m playwright install chromium
python docs/screenshots/cek.py
```
