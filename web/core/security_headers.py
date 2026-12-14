"""Güvenlik başlıkları (Content-Security-Policy dahil).

Neden?

Önceki bir güvenlik incelemesinde CSP'nin olmadığı açık sorun olarak yazılmıştı.
Sayfa şu anda üç ayrı kaynaktan içerik gösteriyor:

* Kullanıcı yazdığı makale/soru gövdesi (HTML) → `mark_safe` ile basılıyor
  (artık `posts/html_sanitizer.py` ile temizleniyor, ama CSP ikinci katman).
* CKEditor (cdn.ckeditor.com) ve Bootstrap/ikonlar (cdn.jsdelivr.net).
* Google Fonts + GA4 (googletagmanager).

CSP'nin en degerli parcalari burada `object-src 'none'`, `base-uri 'self'`,
`form-action 'self'` ve `frame-ancestors 'none'` — bunlar HTML enjeksiyonu
olsa bile base-tag/form-hijacking/clickjacking ve plugin icerigi yollarini
kapatir.

Politika `CSP_CONTENT` ortam degiskeniyle tamamen degistirilebilir: bir
kaynak yanlislikla engellenirse kod deploy etmeden duzeltilebilir.
"""

from __future__ import annotations

import os
from functools import lru_cache

from django.conf import settings
from django.utils.deprecation import MiddlewareMixin

# Varsayilan politika. Sitenin gercekten kullandigi kaynaklar tarandi
# (posts/templates/**) ve sadece onlara izin verildi.
#
# 'unsafe-inline'/'unsafe-eval' gerekiyor: 31 inline <script> etiketi ve
# CKEditor var. Asil koruma HTML temizleyicide; CSP ikinci katman.
DEFAULT_CSP = "; ".join(
    [
        "default-src 'self'",
        "base-uri 'self'",
        "object-src 'none'",
        "frame-ancestors 'none'",
        "form-action 'self'",
        "script-src 'self' 'unsafe-inline' 'unsafe-eval' "
        "https://cdn.jsdelivr.net https://cdn.ckeditor.com "
        "https://www.googletagmanager.com",
        "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net "
        "https://cdn.ckeditor.com https://fonts.googleapis.com",
        "font-src 'self' https://fonts.gstatic.com https://cdn.jsdelivr.net data:",
        # Kullanici icerigindeki gorseller herhangi bir https kaynagindan
        # gelebilir (blog yazarlari harici gorsel linkleyebiliyor).
        "img-src 'self' data: blob: https:",
        "media-src 'self' data: blob: https:",
        "connect-src 'self' https://www.googletagmanager.com "
        "https://*.google-analytics.com https://*.analytics.google.com",
        "frame-src https://www.googletagmanager.com https://cdn.ckeditor.com",
        "worker-src 'self' blob:",
        "manifest-src 'self'",
        "upgrade-insecure-requests",
    ]
)

DEFAULT_REFERRER_POLICY = 'strict-origin-when-cross-origin'

# Site geolocation/kamera/mikrofon kullanmiyor; bildirim (Notification API)
# kullaniliyor, bu yuzden notifications acik birakilir.
DEFAULT_PERMISSIONS_POLICY = (
    'geolocation=(), camera=(), microphone=(), payment=(), usb=(), '
    'interest-cohort=()'
)

# Site surumu — Web sitesinin hangi build'i oldugunu gostermek icin.
# Sadece marka/versiyon; kisisel veri icermez.
DEFAULT_SITE_VERSION = '2026.10'


def _read_deploy_id_uncached():
    """CI'in her deploy'da urettigi benzersiz kimlik (DEPLOY_ID dosyasi).

    Bu olmadan "deploy gercekten ise yaradi mi" sorusu CEVAPLANAMAZ: site
    eski kodla calismaya devam ediyor ve HTTP 200 donuyor. CI, deploy'dan
    sonra canli sunucudaki `X-Deploy-Id` basligini kendi urettigi kimlikle
    karsilastirir; esit degilse yeni kod canliya cikmamis demektir.

    Dosya yoksa (yerel gelistirme) bos doner.
    """
    path = os.path.join(str(settings.BASE_DIR), 'DEPLOY_ID')
    try:
        with open(path, encoding='utf-8') as fh:
            return fh.read().strip()[:64]
    except OSError:
        return ''


@lru_cache(maxsize=1)
def _read_deploy_id():
    return _read_deploy_id_uncached()


class SecurityHeadersMiddleware(MiddlewareMixin):
    """Yanita guvenlik basliklari ekler."""

    def process_response(self, request, response):
        csp = getattr(settings, 'CSP_CONTENT', None) or DEFAULT_CSP
        if csp:
            response.headers.setdefault('Content-Security-Policy', csp)
        # NOT: Referrer-Policy Django'nun SecurityMiddleware'i tarafindan
        # ZATEN gonderiliyor (varsayilan 'same-origin' — daha kati).
        # Burada setdefault kullanildigi icin ustune yazilmaz; sadece
        # ayar ile degistirmek isteyenler icin ortam degiskeni destegi var.
        referrer = getattr(settings, 'REFERRER_POLICY', None) or DEFAULT_REFERRER_POLICY
        if referrer:
            response.headers.setdefault('Referrer-Policy', referrer)
        permissions = (
            getattr(settings, 'PERMISSIONS_POLICY', None) or DEFAULT_PERMISSIONS_POLICY
        )
        if permissions:
            response.headers.setdefault('Permissions-Policy', permissions)
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')

        # Surum + deploy kimligi (CI deploy dogrulamasi icin).
        response.headers.setdefault('X-Site-Version', DEFAULT_SITE_VERSION)
        deploy_id = _read_deploy_id()
        if deploy_id:
            response.headers.setdefault('X-Deploy-Id', deploy_id)

        return response
