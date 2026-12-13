"""API uygulama yapilandirmasi.

Buradaki `ready()` sadece bir sefer calisir (surec basinda). Amaci: **medya
dizini tutarsizligini sessizce gecmemek.** API ve WEB ayri cPanel hesabinda
ayri docroot'larda calisiyor ve bu yuzden `MEDIA_ROOT` varsayilandigi gibi
kalirsa API'nin yukledigi profil fotograflari WEB'in `/media/` dizininde
bulunmadigi icin 404 doner.
"""

import logging
import os
from urllib.parse import urlparse

from django.apps import AppConfig
from django.conf import settings

logger = logging.getLogger(__name__)


class ApiConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'api'

    def ready(self):
        self._media_uyarisini_kontrol_et()

    def _media_uyarisini_kontrol_et(self):
        """MEDIA_ROOT ile gosterilen medya URL'i ayni yeri gosteriyor mu?

        `PUBLIC_SITE_BASE_URL` WEB domain'ini gosteriyorsa (ornegin
        https://fitrehber.com.tr) ama `MEDIA_ROOT` API'nin kendi varsayilan
        dizinindeyse, API'nin urettigi medya adresleri 404 verir.
        """
        if os.environ.get('MEDIA_ROOT'):
            # Operator acikca ayarladi -> guveniyoruz.
            return

        public_base = getattr(settings, 'PUBLIC_SITE_BASE_URL', '') or ''
        if not public_base:
            return

        public_host = urlparse(public_base).netloc
        if not public_host:
            return

        # Ayni host ise sorun yok (API kendi medyasini sunuyor).
        if public_host == urlparse('https://' + (settings.ALLOWED_HOSTS[0] if settings.ALLOWED_HOSTS else '')).netloc:
            return

        api_hosts = {h.strip() for h in settings.ALLOWED_HOSTS}
        if public_host in api_hosts:
            return

        logger.warning(
            'MEDIA_ROOT ortam degiskeni ayarli DEGIL ve PUBLIC_SITE_BASE_URL=%s '
            'WEB domainini gosteriyor. API bu dizine yaziyor ama medya '
            'adresleri WEBin /media/ dizininden servis ediliyor; profil '
            'fotograflari 404 doner. Cozum: cPanel env degerlerine '
            'MEDIA_ROOT=<WEBin media dizini> ekleyin.',
            public_base,
        )
