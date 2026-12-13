"""README ekran goruntulerini seed_demo verisiyle yeniden ceker.

Kullanim (web 8000, istege bagli Flutter web 8080 portunda calisirken):
    pip install playwright && python -m playwright install chromium
    python docs/screenshots/cek.py

Ciktilar bu klasore PNG olarak yazilir. Gercek kullanici verisi kullanma.
"""
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

WEB = os.environ.get('WEB_URL', 'http://localhost:8000')
MOBIL = os.environ.get('MOBIL_URL', '')  # orn. http://localhost:8080
KULLANICI = os.environ.get('DEMO_KULLANICI', 'demo_uye')
SIFRE = os.environ.get('FITREHBER_DEMO_SIFRE', 'fitrehber-demo')
HEDEF = Path(__file__).resolve().parent


def giris(page):
    page.goto(f'{WEB}/giris/')
    page.fill('input[name=username]', KULLANICI)
    page.fill('input[name=password]', SIFRE)
    page.locator('form:has(input[name=password]) [type=submit]').first.click()
    page.wait_for_load_state('networkidle')


def cerez_bandini_kapat(page):
    buton = page.get_by_role('button', name='Reddet')
    if buton.count() and buton.first.is_visible():
        buton.first.click()
        page.wait_for_timeout(300)


def cek(page, yol, dosya, tam_sayfa=False):
    page.goto(f'{WEB}{yol}')
    page.wait_for_load_state('networkidle')
    cerez_bandini_kapat(page)
    page.wait_for_timeout(800)
    page.screenshot(path=str(HEDEF / dosya), full_page=tam_sayfa)
    print('yazildi:', dosya)


def main():
    with sync_playwright() as p:
        tarayici = p.chromium.launch()

        masaustu = tarayici.new_page(viewport={'width': 1440, 'height': 900}, device_scale_factor=1)
        cek(masaustu, '/', 'web-anasayfa.png')
        cek(masaustu, '/kalori-hesaplama/', 'web-kalori-hesaplama.png')
        giris(masaustu)
        cek(masaustu, '/beslenme/', 'web-beslenme.png')
        cek(masaustu, '/forum/', 'web-forum.png')

        telefon = tarayici.new_page(
            viewport={'width': 390, 'height': 844}, device_scale_factor=2, is_mobile=True, has_touch=True,
        )
        giris(telefon)
        cek(telefon, '/beslenme/', 'web-mobil-beslenme.png')

        if MOBIL:
            uygulama = tarayici.new_page(viewport={'width': 390, 'height': 844}, device_scale_factor=2)
            uygulama.goto(MOBIL)
            uygulama.wait_for_timeout(12000)
            uygulama.screenshot(path=str(HEDEF / 'mobil-acilis.png'))
            print('yazildi: mobil-acilis.png')

        tarayici.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
