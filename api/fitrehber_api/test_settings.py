"""Test runner settings — DB-baglantili testler icin sqlite in-memory.

manage.py test --settings=fitrehber_api.test_settings ile calistirilir.
Production settings.py icindeki MySQL baglantisi atlanir; testler ne
network ne de gercek DB ister."""
from .settings import *  # noqa: F401,F403

SECRET_KEY = "fitrehber-test-secret-key-for-local-tests-2026"
ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

# Production'da DB cache tablosu (rate_limit_cache_table) kullanilir; testlerde
# ayri tabloda acmak yerine LocMemCache yeterli ve hizli.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "test-cache",
    }
}

# Production'daki guvenlik basliklari (SECURE_SSL_REDIRECT, HSTS, secure cookies)
# testte aktif kalirsa test istemcisi 301 alir ve butun testler kirilir.
# web/core/test_settings.py ile ayni politikayi uygula.
DEBUG = True
SECURE_SSL_REDIRECT = False
SECURE_HSTS_SECONDS = 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = 'DENY'

# Hizli auth — bcrypt yerine MD5, testlerde sadece password roundtrip yeter.
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]

# Mimo'ya gercek istek atmasin diye fallback bir key set ediliyor.
MIMO_API_KEY = "test-key"
