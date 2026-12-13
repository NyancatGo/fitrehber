"""giris_yap view'inin davranis ve guvenlik testleri.

Bu view uzun sure testsizdi. Icindeki "dogrulanmamis hesap" dali guvenlik
acisindan hassas oldugu icin (hesap enumerasyonu + parola hash maliyeti)
davranisi burada kilitleniyor.
"""
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse


TEST_CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "giris-view-tests",
    }
}


@override_settings(
    CACHES=TEST_CACHES,
    RATELIMIT_CACHE_PREFIX="test_giris_view",
    # Bu dosya view mantigini test ediyor; limit ayri dosyada test edildigi
    # icin burada devre disi birakilacak kadar yuksek tutuluyor.
    RATELIMIT_LOGIN_MAX=10_000,
    RATELIMIT_GLOBAL_ANONYMOUS=10_000,
    RATELIMIT_GLOBAL_AUTHENTICATED=10_000,
    RATELIMIT_REACTION_MAX=10_000,
)
class GirisYapViewTests(TestCase):
    PAROLA = "GucluParola123!"

    def setUp(self):
        cache.clear()
        self.url = reverse("giris")
        self.aktif = User.objects.create_user(
            username="aktifkullanici",
            email="aktif@example.com",
            password=self.PAROLA,
        )
        self.pasif = User.objects.create_user(
            username="pasifkullanici",
            email="pasif@example.com",
            password=self.PAROLA,
            is_active=False,
        )

    def _post(self, username, password):
        return self.client.post(self.url, {"username": username, "password": password})

    # --- mutlu yol ---------------------------------------------------------

    def test_dogru_bilgiyle_giris_yapilir(self):
        response = self._post(self.aktif.username, self.PAROLA)

        self.assertRedirects(response, reverse("anasayfa"), fetch_redirect_response=False)
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.aktif.pk)

    def test_email_ile_de_giris_yapilir(self):
        response = self._post(self.aktif.email, self.PAROLA)

        self.assertRedirects(response, reverse("anasayfa"), fetch_redirect_response=False)
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.aktif.pk)

    def test_banli_kullanici_giremez(self):
        self.aktif.profil.is_banned = True
        self.aktif.profil.save()

        response = self._post(self.aktif.username, self.PAROLA)

        self.assertEqual(response.status_code, 403)
        self.assertNotIn("_auth_user_id", self.client.session)

    # --- dogrulama bekleyen hesap -----------------------------------------

    def test_pasif_kullanici_dogru_parolayla_dogrulama_modali_gorur(self):
        response = self._post(self.pasif.username, self.PAROLA)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["verification_pending"])
        self.assertEqual(response.context["pending_email"], self.pasif.email)
        self.assertNotIn("_auth_user_id", self.client.session)

    # --- sizinti karsiti kontroller ---------------------------------------

    def test_pasif_kullanici_yanlis_parolayla_modal_gormez(self):
        """Yanlis parola, hesabin varligini ele vermemeli."""
        response = self._post(self.pasif.username, "YanlisParola123!")

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context.get("verification_pending", False))
        self.assertIsNone(response.context.get("pending_email"))

    def test_olmayan_kullanici_modal_gormez(self):
        response = self._post("olmayankullanici", self.PAROLA)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context.get("verification_pending", False))

    def test_aktif_kullanici_yanlis_parolayla_modal_gormez(self):
        """Aktif hesap yanlis parolada 'dogrulama bekliyor' dalina dusmemeli."""
        response = self._post(self.aktif.username, "YanlisParola123!")

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context.get("verification_pending", False))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_basarisiz_denemede_form_stilini_korur(self):
        """Basarisiz POST'ta da alanlar form-control sinifini tasimali."""
        response = self._post(self.aktif.username, "YanlisParola123!")

        form = response.context["form"]
        for field in form.fields.values():
            self.assertEqual(field.widget.attrs.get("class"), "form-control")

    def test_get_formu_stilli_dondurur(self):
        response = self.client.get(self.url)

        form = response.context["form"]
        for field in form.fields.values():
            self.assertEqual(field.widget.attrs.get("class"), "form-control")
