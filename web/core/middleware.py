from __future__ import annotations

import logging
import time

from django.conf import settings
from django.core.cache import cache
from django.db import DatabaseError
from django.http import JsonResponse
from django.shortcuts import render

from core.models import BannedIP
from core.security_utils import get_client_ip

logger = logging.getLogger(__name__)


class RateLimitMiddleware:
    """Comfort-first rate limiter with manual IP bans and scoped cooldowns."""

    SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
    COMMENT_PATH_PREFIXES = ("/yorum-yap/", "/cevap-ver/", "/detay/", "/makale/", "/soru/")

    # Parola denenen her endpoint. Bunlar exempt_paths'ten ONCE kontrol edilir:
    # /admin/ muaf oldugu icin Django admin login'i eskiden hic limitlenmiyordu.
    # /hesap/ altindakiler django.contrib.auth.urls'ten geliyor (core/urls.py).
    # /hesap/password_reset/ sitenin FIILEN kullandigi sifirlama adresi —
    # giris.html oradan link veriyor; allauth'un /accounts/... karsiligi
    # erisilebilir ama pratikte kullanilmiyor. Ikisi de listede.
    LOGIN_PATHS = (
        "/giris/",
        "/admin/login/",
        "/accounts/login/",
        "/accounts/password/reset/",
        "/hesap/login/",
        "/hesap/password_reset/",
    )

    def __init__(self, get_response):
        self.get_response = get_response
        self.cache_prefix = getattr(settings, "RATELIMIT_CACHE_PREFIX", "rate_limit_v2")
        self.exempt_paths = tuple(
            getattr(
                settings,
                "RATELIMIT_EXEMPT_PATHS",
                (
                    "/static/",
                    "/media/",
                    "/admin/",
                    "/aktivite-kaydet/",
                    "/canli-arama/",
                ),
            )
        )
        self.manual_ban_cache_ttl = getattr(settings, "RATELIMIT_MANUAL_BAN_CACHE_TTL", 300)

        self.global_window = getattr(settings, "RATELIMIT_GLOBAL_WINDOW", 60)
        self.global_penalty = getattr(settings, "RATELIMIT_GLOBAL_PENALTY", 60)
        # Varsayilanlar core/settings.py ile BIREBIR ayni olmali. Once
        # farkliydi (240/120/5/20) ve settings degerleri prod'da yestigi icin
        # fark gorunmuyordu; ama settings eksik/override_settings boslugunda
        # middleware varsayilani devreye giriyor ve daha SIKI bir limit
        # uyguluyordu — yani "sessizce davranis degisiyor" durumu.
        self.global_authenticated = getattr(settings, "RATELIMIT_GLOBAL_AUTHENTICATED", 600)
        self.global_anonymous = getattr(settings, "RATELIMIT_GLOBAL_ANONYMOUS", 300)

        self.comment_max = getattr(settings, "RATELIMIT_COMMENT_MAX", 15)
        self.comment_window = getattr(settings, "RATELIMIT_COMMENT_WINDOW", 60)
        self.comment_penalty = getattr(settings, "RATELIMIT_COMMENT_PENALTY", 60)

        self.reaction_max = getattr(settings, "RATELIMIT_REACTION_MAX", 60)
        self.reaction_window = getattr(settings, "RATELIMIT_REACTION_WINDOW", 30)
        self.reaction_penalty = getattr(settings, "RATELIMIT_REACTION_PENALTY", 10)

        self.login_max = getattr(settings, "RATELIMIT_LOGIN_MAX", 8)
        self.login_window = getattr(settings, "RATELIMIT_LOGIN_WINDOW", 300)
        self.login_penalty = getattr(settings, "RATELIMIT_LOGIN_PENALTY", 900)

        # Limiter bozuldugunda kaba kuvvet korumasinin sessizce kaybolmasini
        # onleyen devre kesici. Esik deger: arka arkaya bu kadar hata olmadan
        # hicbir gecici ariza meşru kullanicilari etkilemez.
        self.login_failclosed_threshold = getattr(
            settings, "RATELIMIT_LOGIN_FAILCLOSED_THRESHOLD", 10
        )
        self.login_failclosed_cooldown = getattr(
            settings, "RATELIMIT_LOGIN_FAILCLOSED_COOLDOWN", 120
        )

    def __call__(self, request):
        try:
            path = request.path_info or request.path
            ip_address = get_client_ip(request)

            if self._is_manually_banned(ip_address):
                return self._limit_response(
                    request,
                    error_code="MANUAL_IP_BAN",
                    message="Bu IP adresi engellenmiş durumda.",
                    penalty_time=None,
                    level=3,
                )

            # Parola denemeleri exempt_paths'ten ONCE limitlenir; aksi halde
            # /admin/ muafiyeti Django admin login'ini korumasiz birakiyor.
            # Aktor her zaman IP: saldirgan tanimi geregi anonim.
            login_response = self._check_login_limit(request, path, ip_address)
            if login_response is not None:
                return login_response

            if self._is_exempt_path(path):
                return self.get_response(request)

            actor_key, actor_type = self._actor_key(request, ip_address)

            scoped_response = self._check_scoped_limits(request, actor_key)
            if scoped_response is not None:
                return scoped_response

            global_response = self._check_global_limit(request, actor_key, actor_type)
            if global_response is not None:
                return global_response
        except Exception:
            # Fail-open: site erisilebilirligi onceliklidir, limiter hatasinda
            # tum siteyi dusurmemek icin istek gecirilir. ANCAK bu durum sessiz
            # olmamali: kaba kuvvet korumasi tam da bu anda kayboluyor.
            # logger.exception() traceback'i ERROR seviyesinde kaydeder.
            logger.exception(
                "RateLimitMiddleware hatasi (fail-open) — path=%s", path
            )
            blocked = self._fail_closed_login_response(request, path)
            if blocked is not None:
                return blocked

        return self.get_response(request)

    def _fail_closed_login_response(self, request, path: str):
        """Limiter bozuldugu halde giris denemelerini korumasiz birakma.

        Devre kesici: limiter arka arkaya `login_failclosed_threshold` kez
        hata verirse, giris yollari gecici olarak 429 dondurulur. Boylece
        "limiter coktu" aninda kaba kuvvet korumasi sessizce kaybolmaz.

        Sayac cache'e yazilir. Cache de bozuksa sayac yazilamaz ve bu durumda
        fail-open devam eder — siteyi dusurmek, kullaniciyi korumaktan kotudur.
        """
        if not self._is_login_attempt(request, path):
            return None

        error_key = self._cache_key("limiter_error", "login")
        try:
            failures = cache.get(error_key, 0) + 1
            cache.set(error_key, failures, self.login_failclosed_cooldown)
        except Exception:
            logger.exception("Limiter hata sayaci yazilamadi; fail-open devam ediyor")
            return None

        if failures < self.login_failclosed_threshold:
            return None

        return self._limit_response(
            request,
            error_code="RATE_LIMIT_UNAVAILABLE",
            message=(
                "Giriş denemeleri geçici olarak sınırlandırıldı. "
                "Lütfen biraz sonra tekrar deneyin."
            ),
            penalty_time=self.login_failclosed_cooldown,
            level=2,
        )

    def _is_exempt_path(self, path: str) -> bool:
        return any(path.startswith(prefix) for prefix in self.exempt_paths)

    def _is_ajax(self, request) -> bool:
        return (
            request.headers.get("x-requested-with") == "XMLHttpRequest"
            or request.headers.get("sec-fetch-mode") == "cors"
        )

    def _cache_key(self, *parts: object) -> str:
        clean_parts = [str(part).strip(":") for part in parts]
        return ":".join([self.cache_prefix, *clean_parts])

    def _actor_key(self, request, ip_address: str) -> tuple[str, str]:
        user = getattr(request, "user", None)
        if getattr(user, "is_authenticated", False):
            return f"user:{user.pk}", "authenticated"
        return f"ip:{ip_address}", "anonymous"

    def _is_manually_banned(self, ip_address: str) -> bool:
        cache_key = self._cache_key("manual_ban", ip_address)
        cached = cache.get(cache_key)
        if cached is not None:
            return bool(cached)

        try:
            is_banned = BannedIP.objects.filter(ip_address=ip_address).exists()
        except DatabaseError:
            is_banned = False

        cache.set(cache_key, is_banned, self.manual_ban_cache_ttl)
        return is_banned

    def _is_login_attempt(self, request, path: str) -> bool:
        if request.method != "POST":
            return False
        return any(path.startswith(prefix) for prefix in self.LOGIN_PATHS)

    def _check_login_limit(self, request, path: str, ip_address: str):
        """Parola deneme endpoint'lerinde IP basina kaba kuvvet limiti.

        Diger scope'lardan iki farki var:
          1. exempt_paths'ten once calisir (/admin/ muafiyeti delik biraktigi icin).
          2. Aktor her zaman IP — giris denemesi tanimi geregi anonim, kullanici
             bazli anahtar saldirgana sinirsiz deneme verirdi.
        """
        if not self._is_login_attempt(request, path):
            return None

        return self._check_limited_scope(
            request=request,
            actor_key=f"ip:{ip_address}",
            scope="login",
            limit=self.login_max,
            window=self.login_window,
            penalty=self.login_penalty,
            error_code="LOGIN_PENALTY",
            message=(
                "Çok fazla giriş denemesi yapıldı. "
                "Lütfen bir süre bekleyip tekrar deneyin."
            ),
            level=2,
        )

    def _check_scoped_limits(self, request, actor_key: str):
        if self._is_comment_action(request):
            return self._check_limited_scope(
                request=request,
                actor_key=actor_key,
                scope="comment",
                limit=self.comment_max,
                window=self.comment_window,
                penalty=self.comment_penalty,
                error_code="COMMENT_PENALTY",
                message="Çok hızlı yorum yapıyorsunuz. Lütfen biraz bekleyin.",
                level=0,
            )

        if request.method not in self.SAFE_METHODS:
            return self._check_limited_scope(
                request=request,
                actor_key=actor_key,
                scope="action",
                limit=self.reaction_max,
                window=self.reaction_window,
                penalty=self.reaction_penalty,
                error_code="BURST_PENALTY",
                message="Çok hızlı işlem yapıyorsunuz. Lütfen biraz bekleyin.",
                level=0,
            )

        return None

    def _check_global_limit(self, request, actor_key: str, actor_type: str):
        limit = (
            self.global_authenticated
            if actor_type == "authenticated"
            else self.global_anonymous
        )
        return self._check_limited_scope(
            request=request,
            actor_key=actor_key,
            scope="global",
            limit=limit,
            window=self.global_window,
            penalty=self.global_penalty,
            error_code="RATE_LIMIT",
            message="Çok fazla istek gönderildi. Lütfen biraz bekleyin.",
            level=1,
        )

    def _is_comment_action(self, request) -> bool:
        if request.method != "POST":
            return False
        path = request.path_info or request.path
        return any(path.startswith(prefix) for prefix in self.COMMENT_PATH_PREFIXES)

    def _check_limited_scope(
        self,
        *,
        request,
        actor_key: str,
        scope: str,
        limit: int,
        window: int,
        penalty: int,
        error_code: str,
        message: str,
        level: int,
    ):
        now = int(time.time())
        cooldown_key = self._cache_key("cooldown", scope, actor_key)
        remaining = self._cooldown_remaining(cooldown_key, now)
        if remaining > 0:
            return self._limit_response(
                request,
                error_code=error_code,
                message=message,
                penalty_time=remaining,
                level=level,
            )

        counter_key = self._cache_key("counter", scope, actor_key)
        current_count = self._increment_counter(counter_key, window)

        if current_count > limit:
            cooldown_until = now + penalty
            cache.set(cooldown_key, cooldown_until, penalty)
            return self._limit_response(
                request,
                error_code=error_code,
                message=message,
                penalty_time=penalty,
                level=level,
            )

        return None

    def _increment_counter(self, key: str, window: int) -> int:
        try:
            return cache.incr(key)
        except ValueError:
            cache.set(key, 1, window)
            return 1

    def _cooldown_remaining(self, key: str, now: int) -> int:
        cooldown_until = cache.get(key)
        if not cooldown_until:
            return 0
        return max(int(cooldown_until) - now, 0)

    def _limit_response(
        self,
        request,
        *,
        error_code: str,
        message: str,
        penalty_time: int | None,
        level: int,
    ):
        if self._is_ajax(request):
            payload = {"error": error_code, "message": message}
            if penalty_time is not None:
                payload["penalty_time"] = penalty_time
            return JsonResponse(payload, status=429)

        return render(
            request,
            "rate_limit_429.html",
            {
                "level": level,
                "burst_penalty": penalty_time or self.global_penalty,
                "is_post": request.method == "POST",
                "referer": request.META.get("HTTP_REFERER", "/"),
            },
            status=429,
        )
