import json

from django.contrib.auth.models import AnonymousUser, User
from django.core.cache import cache
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings

from core.middleware import RateLimitMiddleware
from core.models import BannedIP


TEST_CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "rate-limit-middleware-tests",
    }
}


@override_settings(
    CACHES=TEST_CACHES,
    RATELIMIT_CACHE_PREFIX="test_rate_limit",
    RATELIMIT_EXEMPT_PATHS=("/aktivite-kaydet/",),
    RATELIMIT_MANUAL_BAN_CACHE_TTL=1,
    RATELIMIT_GLOBAL_WINDOW=60,
    RATELIMIT_GLOBAL_AUTHENTICATED=40,
    RATELIMIT_GLOBAL_ANONYMOUS=2,
    RATELIMIT_GLOBAL_PENALTY=60,
    RATELIMIT_COMMENT_MAX=5,
    RATELIMIT_COMMENT_WINDOW=60,
    RATELIMIT_COMMENT_PENALTY=120,
    RATELIMIT_REACTION_MAX=20,
    RATELIMIT_REACTION_WINDOW=30,
    RATELIMIT_REACTION_PENALTY=20,
)
class RateLimitMiddlewareTests(TestCase):
    def setUp(self):
        cache.clear()
        self.factory = RequestFactory()

    def _middleware(self):
        return RateLimitMiddleware(lambda request: HttpResponse("ok"))

    def _request(self, method="get", path="/", user=None, ajax=False, ip="10.0.0.1"):
        request_method = getattr(self.factory, method.lower())
        headers = {"REMOTE_ADDR": ip}
        if ajax:
            headers["HTTP_X_REQUESTED_WITH"] = "XMLHttpRequest"
        request = request_method(path, **headers)
        request.user = user or AnonymousUser()
        return request

    def test_authenticated_navigation_allows_configured_limit(self):
        user = User.objects.create_user(username="nav", password="x")
        middleware = self._middleware()

        for _ in range(40):
            response = middleware(self._request(user=user))
            self.assertEqual(response.status_code, 200)

        response = middleware(self._request(user=user))
        self.assertEqual(response.status_code, 429)

    def test_anonymous_global_limit_is_temporary_and_does_not_create_banned_ip(self):
        middleware = self._middleware()

        self.assertEqual(middleware(self._request()).status_code, 200)
        self.assertEqual(middleware(self._request()).status_code, 200)

        response = middleware(self._request())
        self.assertEqual(response.status_code, 429)
        self.assertEqual(BannedIP.objects.count(), 0)

    @override_settings(RATELIMIT_GLOBAL_AUTHENTICATED=2)
    def test_authenticated_users_on_same_ip_have_separate_counters(self):
        user_one = User.objects.create_user(username="same-ip-one", password="x")
        user_two = User.objects.create_user(username="same-ip-two", password="x")
        middleware = self._middleware()

        self.assertEqual(middleware(self._request(user=user_one)).status_code, 200)
        self.assertEqual(middleware(self._request(user=user_one)).status_code, 200)
        self.assertEqual(middleware(self._request(user=user_two)).status_code, 200)

        response = middleware(self._request(user=user_one))
        self.assertEqual(response.status_code, 429)

    def test_comment_limit_allows_five_then_returns_ajax_penalty(self):
        user = User.objects.create_user(username="commenter", password="x")
        middleware = self._middleware()

        for _ in range(5):
            response = middleware(
                self._request(method="post", path="/detay/1/", user=user, ajax=True)
            )
            self.assertEqual(response.status_code, 200)

        response = middleware(
            self._request(method="post", path="/detay/1/", user=user, ajax=True)
        )
        self.assertEqual(response.status_code, 429)
        payload = json.loads(response.content)
        self.assertEqual(payload["error"], "COMMENT_PENALTY")
        self.assertEqual(payload["penalty_time"], 120)

    @override_settings(RATELIMIT_GLOBAL_ANONYMOUS=1)
    def test_activity_ping_path_does_not_fill_global_counter(self):
        middleware = self._middleware()

        for _ in range(3):
            response = middleware(self._request(method="post", path="/aktivite-kaydet/"))
            self.assertEqual(response.status_code, 200)

        response = middleware(self._request())
        self.assertEqual(response.status_code, 200)


from django.core.management import call_command
from io import StringIO

@override_settings(
    CACHES=TEST_CACHES,
    RATELIMIT_CACHE_PREFIX="test_rate_limit",
)
class ClearRatelimitCommandTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username="blocked_user", password="x")

    def test_clear_by_ip(self):
        # Set some rate limit keys for IP
        ip = "192.168.1.1"
        cooldown_key = "test_rate_limit:cooldown:global:ip:192.168.1.1"
        counter_key = "test_rate_limit:counter:global:ip:192.168.1.1"
        
        cache.set(cooldown_key, 12345, 60)
        cache.set(counter_key, 5, 60)
        
        self.assertEqual(cache.get(cooldown_key), 12345)
        self.assertEqual(cache.get(counter_key), 5)

        # Run command for IP
        out = StringIO()
        call_command("clear_ratelimit", f"--ip={ip}", stdout=out)
        
        # Verify keys are deleted
        self.assertIsNone(cache.get(cooldown_key))
        self.assertIsNone(cache.get(counter_key))
        self.assertIn("Successfully cleared rate limit for ip:192.168.1.1", out.getvalue())

    def test_clear_by_user(self):
        # Set keys for User
        user_id = self.user.pk
        cooldown_key = f"test_rate_limit:cooldown:global:user:{user_id}"
        counter_key = f"test_rate_limit:counter:global:user:{user_id}"
        
        cache.set(cooldown_key, 12345, 60)
        cache.set(counter_key, 5, 60)
        
        self.assertEqual(cache.get(cooldown_key), 12345)
        self.assertEqual(cache.get(counter_key), 5)

        # Run command for User
        out = StringIO()
        call_command("clear_ratelimit", f"--user={self.user.username}", stdout=out)
        
        # Verify keys are deleted
        self.assertIsNone(cache.get(cooldown_key))
        self.assertIsNone(cache.get(counter_key))
        self.assertIn(f"Successfully cleared rate limit for user:{user_id}", out.getvalue())



LOGIN_TEST_CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "rate-limit-login-tests",
    }
}


@override_settings(
    CACHES=LOGIN_TEST_CACHES,
    RATELIMIT_CACHE_PREFIX="test_login_limit",
    # /admin/ bilerek muaf birakiliyor: giris limitinin muafiyet listesinden
    # ONCE calistigini kanitlamak bu testlerin asil amaci.
    RATELIMIT_EXEMPT_PATHS=("/admin/", "/static/"),
    RATELIMIT_MANUAL_BAN_CACHE_TTL=1,
    RATELIMIT_GLOBAL_WINDOW=60,
    RATELIMIT_GLOBAL_AUTHENTICATED=10_000,
    RATELIMIT_GLOBAL_ANONYMOUS=10_000,
    RATELIMIT_GLOBAL_PENALTY=60,
    RATELIMIT_COMMENT_MAX=10_000,
    RATELIMIT_REACTION_MAX=10_000,
    RATELIMIT_LOGIN_MAX=3,
    RATELIMIT_LOGIN_WINDOW=300,
    RATELIMIT_LOGIN_PENALTY=900,
)
class LoginRateLimitTests(TestCase):
    """Parola deneme endpoint'lerinde kaba kuvvet limiti."""

    def setUp(self):
        cache.clear()
        self.factory = RequestFactory()

    def _middleware(self):
        return RateLimitMiddleware(lambda request: HttpResponse("ok"))

    def _post(self, path, ip="10.0.0.9", ajax=False):
        headers = {"REMOTE_ADDR": ip}
        if ajax:
            headers["HTTP_X_REQUESTED_WITH"] = "XMLHttpRequest"
        request = self.factory.post(path, {"username": "a", "password": "b"}, **headers)
        request.user = AnonymousUser()
        return request

    def test_login_post_blocked_after_limit(self):
        middleware = self._middleware()

        for _ in range(3):
            self.assertEqual(middleware(self._post("/giris/")).status_code, 200)

        self.assertEqual(middleware(self._post("/giris/")).status_code, 429)

    def test_admin_login_limited_despite_exempt_path(self):
        """/admin/ muaf olsa da /admin/login/ parola denemesi limitlenir."""
        middleware = self._middleware()

        for _ in range(3):
            self.assertEqual(middleware(self._post("/admin/login/")).status_code, 200)

        self.assertEqual(middleware(self._post("/admin/login/")).status_code, 429)

    def test_admin_panel_itself_stays_exempt(self):
        """Panel ici islemler (login disi) muafiyetini korur, 429 gormez."""
        middleware = self._middleware()

        for _ in range(50):
            request = self.factory.post(
                "/admin/posts/icerik/", {"x": "1"}, REMOTE_ADDR="10.0.0.9"
            )
            request.user = AnonymousUser()
            self.assertEqual(middleware(request).status_code, 200)

    def test_limit_is_per_ip(self):
        """Bir IP kilitlenince digeri etkilenmez."""
        middleware = self._middleware()

        for _ in range(4):
            middleware(self._post("/giris/", ip="10.0.0.1"))

        self.assertEqual(middleware(self._post("/giris/", ip="10.0.0.1")).status_code, 429)
        self.assertEqual(middleware(self._post("/giris/", ip="10.0.0.2")).status_code, 200)

    def test_get_requests_are_not_counted(self):
        """Giris sayfasini acmak limiti tuketmez; yalniz POST sayilir."""
        middleware = self._middleware()

        for _ in range(20):
            request = self.factory.get("/giris/", REMOTE_ADDR="10.0.0.9")
            request.user = AnonymousUser()
            self.assertEqual(middleware(request).status_code, 200)

        self.assertEqual(middleware(self._post("/giris/")).status_code, 200)

    def test_password_reset_is_covered(self):
        middleware = self._middleware()

        for _ in range(3):
            middleware(self._post("/accounts/password/reset/"))

        self.assertEqual(
            middleware(self._post("/accounts/password/reset/")).status_code, 429
        )

    def test_site_password_reset_is_covered(self):
        """giris.html'in link verdigi GERCEK sifirlama adresi de kapsanir."""
        middleware = self._middleware()

        for _ in range(3):
            middleware(self._post("/hesap/password_reset/"))

        self.assertEqual(
            middleware(self._post("/hesap/password_reset/")).status_code, 429
        )

    def test_django_auth_login_is_covered(self):
        """django.contrib.auth.urls /hesap/login/ acar; o da parola dener."""
        middleware = self._middleware()

        for _ in range(3):
            middleware(self._post("/hesap/login/"))

        self.assertEqual(middleware(self._post("/hesap/login/")).status_code, 429)

    def test_ajax_login_gets_json_error(self):
        middleware = self._middleware()

        for _ in range(3):
            middleware(self._post("/giris/", ajax=True))

        response = middleware(self._post("/giris/", ajax=True))
        self.assertEqual(response.status_code, 429)
        self.assertEqual(json.loads(response.content)["error"], "LOGIN_PENALTY")
