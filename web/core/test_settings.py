from .settings import *  # noqa: F401,F403


DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "test-cache",
    }
}

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}

# Testler tek bir paylasilan LocMemCache kullaniyor ve TestCase cache'i testler
# arasinda temizlemiyor; bu yuzden RateLimitMiddleware'in global istek sayaci tum
# kosu boyunca birikir. Rate-limit testleri kendi limitlerini @override_settings +
# cache.clear() ile ayarladigindan, global varsayilani cok yuksek tutmak ILGISIZ
# testlerde (beslenme, resim vb.) kazara 429 olusmasini engeller.
RATELIMIT_GLOBAL_AUTHENTICATED = 1_000_000
RATELIMIT_GLOBAL_ANONYMOUS = 1_000_000
# Her POST "action" (reaction_max=20/30sn) ve yorum endpoint'leri "comment" bucket'ina
# da yaziliyor; bunlari da yukselt ki birikim baska testleri 429 ile dusurmesin.
RATELIMIT_REACTION_MAX = 1_000_000
RATELIMIT_COMMENT_MAX = 1_000_000
# Ayni birikme sorunu "login" bucket'i icin de gecerli: tests_email.py tek kosuda
# /hesap/password_reset/ adresine 8'den fazla POST atiyor ve varsayilan limit 8.
# Kaba kuvvet limitinin kendisi core/tests_rate_limit.py'de kendi cache'inde
# test ediliyor; burada yukseltmek o kapsami zayiflatmaz.
RATELIMIT_LOGIN_MAX = 1_000_000

# Test ortamı için güvenlik kısıtlamalarını kapat (301 redirect hatalarını önler)
DEBUG = True
SECURE_SSL_REDIRECT = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_HSTS_SECONDS = 0
