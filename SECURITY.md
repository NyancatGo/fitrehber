# Güvenlik politikası / Security policy

## Desteklenen sürümler

Güvenlik düzeltmeleri yalnızca `main` dalına ve canlı siteye ([fitrehber.com.tr](https://fitrehber.com.tr)) uygulanır.

## Açık bildirme

Bir güvenlik açığı bulduysan **lütfen herkese açık issue açma.** Bunun yerine:

1. GitHub'da bu reponun **Security** sekmesinden **"Report a vulnerability"** ile gizli bildirim gönder (GitHub Private Vulnerability Reporting).
2. Bildirime şunları ekle: etkilenen bileşen (`web`, `api`, `mobile`), adımlar, beklenen ve gerçekleşen davranış, mümkünse kavram kanıtı.

Bildirimi en geç 7 gün içinde yanıtlamayı ve doğrulanan açıkları makul sürede düzeltmeyi hedefliyoruz. Düzeltme yayımlandıktan sonra, istersen adınla teşekkür ederiz.

## Kapsam dışı

- Canlı siteye yönelik hizmet engelleme (DoS) ve otomatik tarama denemeleri
- Başka kullanıcıların hesaplarına veya verilerine erişmeye çalışmak
- Sosyal mühendislik

Lütfen testleri kendi yerel kurulumunda (`seed_demo` verisiyle) yap.

---

**English:** Please do not open public issues for vulnerabilities. Use GitHub's private "Report a vulnerability" button in the Security tab. Test against your own local setup, not the production site.
