"""Paylaşılabilir ve dayanıklı cache backend'i.

Neden paylaşılabilir cache?

API ve WEB **aynı MySQL veritabanını** kullanıyor. Cache'i de DB tablosuna
(``rate_limit_cache_table``) bağlayınca iki sorun birden çözülüyor:

1. **DRF throttle sayaçları artık worker'lar arasında paylaşılıyor.**
   Önceden cache tanımı yoktu, Django varsayılanı ``LocMemCache`` kullanılıyordu;
   bu süreç içi ve kalıcı değildir. Passenger birden fazla worker çalıştırdığında
   her worker kendi sayacını tutuyordu, yani ``auth_login: 20/min`` kuralı
   gerçekte 20 × worker sayısı deneme olarak uygulanıyordu. Restart da tüm
   sayaçları sıfırlıyordu.
2. **Rozet önbelleği artık WEB'den invalidate edilebiliyor.**
   ``Rozet.save()/delete()`` ``fitrehber_rozet_hedefleri`` anahtarını temizler.
   Anahtar DB cache'te yaşadığı için API de bir sonraki istekte güncel hedefi
   döner (önceden API'nin kendi LocMem kopyası 300 saniye bayat kalıyordu).

Neden dayanıklı?

DB cache tablosu, API'nin bağlandığı veritabanında yoksa (ör. API ayrı bir
veritabanına bağlanmış bir kurulum) her istek 500 ile çöker. Bu yüzden tabloya
erişilemezse backend otomatik olarak ``LocMemCache``'e düşer ve API çalışmaya
devam eder — yalnızca throttle sayaçları o süreç için worker başına sayılır.
"""

import logging

from django.core.cache.backends.db import DatabaseCache
from django.core.cache.backends.locmem import LocMemCache

logger = logging.getLogger(__name__)

FALLBACK_LOCATION = 'fitrehber-api-cache-fallback'


class ResilientDatabaseCache(DatabaseCache):
    """DB cache; tablo erişilemezse kalıcı olarak LocMemCache'e düşer.

    Düşüş **kalıcıdır**: bir kez tablo hatası görüldükten sonra sonraki tüm
    operasyonlar da fallback'e gider. Böylece bir ``get`` fallback'e düşüp
    bir ``set`` DB'ye yazmaz; sayaç ve önbellek tutarlı kalır.
    """

    def __init__(self, location, params):
        super().__init__(location, params)
        self._fallback = None
        self._fallback_active = False

    # -- iç yardımcılar -------------------------------------------------

    def _fallback_cache(self):
        if self._fallback is None:
            self._fallback = LocMemCache(FALLBACK_LOCATION, {})
        return self._fallback

    def _activate_fallback(self, exc):
        """Tablo erişilemedi: fallback'i aç ve uyarıyı bir kez logla."""
        if not self._fallback_active:
            self._fallback_active = True
            logger.warning(
                'Cache tablosu (%s) kullanilamadi (%s: %s); LocMemCache ile '
                'devam ediliyor. Throttle sayaclari bu surec icin worker '
                'basina sayilir.',
                getattr(self, '_table', '?'),
                type(exc).__name__,
                exc,
            )
        return self._fallback_cache()

    # -- BaseCache API --------------------------------------------------

    def get(self, key, default=None, version=None):
        if self._fallback_active:
            return self._fallback_cache().get(key, default, version)
        try:
            return super().get(key, default, version)
        except Exception as exc:  # noqa: BLE001 - cache hatası API'yi düşürmemeli
            return self._activate_fallback(exc).get(key, default, version)

    def get_many(self, keys, version=None):
        if self._fallback_active:
            return self._fallback_cache().get_many(keys, version)
        try:
            return super().get_many(keys, version)
        except Exception as exc:  # noqa: BLE001
            return self._activate_fallback(exc).get_many(keys, version)

    def set(self, key, value, timeout=None, version=None):
        if self._fallback_active:
            return self._fallback_cache().set(key, value, timeout, version)
        try:
            return super().set(key, value, timeout, version)
        except Exception as exc:  # noqa: BLE001
            return self._activate_fallback(exc).set(key, value, timeout, version)

    def set_many(self, data, timeout=None, version=None):
        if self._fallback_active:
            return self._fallback_cache().set_many(data, timeout, version)
        try:
            return super().set_many(data, timeout, version)
        except Exception as exc:  # noqa: BLE001
            return self._activate_fallback(exc).set_many(data, timeout, version)

    def add(self, key, value, timeout=None, version=None):
        if self._fallback_active:
            return self._fallback_cache().add(key, value, timeout, version)
        try:
            return super().add(key, value, timeout, version)
        except Exception as exc:  # noqa: BLE001
            return self._activate_fallback(exc).add(key, value, timeout, version)

    def touch(self, key, timeout=None, version=None):
        if self._fallback_active:
            return self._fallback_cache().touch(key, timeout, version)
        try:
            return super().touch(key, timeout, version)
        except Exception as exc:  # noqa: BLE001
            return self._activate_fallback(exc).touch(key, timeout, version)

    def delete(self, key, version=None):
        if self._fallback_active:
            return self._fallback_cache().delete(key, version)
        try:
            return super().delete(key, version)
        except Exception as exc:  # noqa: BLE001
            return self._activate_fallback(exc).delete(key, version)

    def delete_many(self, keys, version=None):
        if self._fallback_active:
            return self._fallback_cache().delete_many(keys, version)
        try:
            return super().delete_many(keys, version)
        except Exception as exc:  # noqa: BLE001
            return self._activate_fallback(exc).delete_many(keys, version)

    def has_key(self, key, version=None):
        if self._fallback_active:
            return self._fallback_cache().has_key(key, version)
        try:
            return super().has_key(key, version)
        except Exception as exc:  # noqa: BLE001
            return self._activate_fallback(exc).has_key(key, version)

    def clear(self):
        if self._fallback_active:
            return self._fallback_cache().clear()
        try:
            return super().clear()
        except Exception as exc:  # noqa: BLE001
            return self._activate_fallback(exc).clear()
