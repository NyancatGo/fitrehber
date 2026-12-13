"""Web ve mobil kayit limitini tek kaynaktan yonetir.

Ayni cache anahtari (`signup_limit_<ip>`) iki yolda da integer sayac olarak
okunur/yazilir. Eski web kodu True/False yaziyordu; current_signup_count
bunu 1/0'a cevirir.
"""
from django.core.cache import cache

from core.security_utils import get_client_ip

SIGNUP_RATE_LIMIT_SECONDS = 86400
SIGNUP_RATE_LIMIT_MAX = 5


def signup_limit_key(request):
    return f"signup_limit_{get_client_ip(request)}"


def current_signup_count(key):
    value = cache.get(key, 0)
    if not isinstance(value, int):
        return 1 if value else 0
    return value


def is_signup_limited(request):
    return current_signup_count(signup_limit_key(request)) >= SIGNUP_RATE_LIMIT_MAX


def increment_signup_count(request):
    key = signup_limit_key(request)
    cache.set(
        key,
        current_signup_count(key) + 1,
        timeout=SIGNUP_RATE_LIMIT_SECONDS,
    )
