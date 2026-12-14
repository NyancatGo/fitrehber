"""Guvenlik basliklari (CSP, Referrer-Policy, Permissions-Policy) testleri.

Once bu basliklar hic gonderilmiyordu (onceki bir guvenlik incelemesinde acik
sorun olarak isaretlenmisti).
"""

from unittest import mock

from django.test import TestCase, override_settings


class SecurityHeadersTests(TestCase):
    def test_csp_header_gonderilir(self):
        response = self.client.get('/')
        self.assertIn('Content-Security-Policy', response.headers)

    def test_csp_guvenli_direktifleri_icerir(self):
        response = self.client.get('/')
        csp = response.headers['Content-Security-Policy']
        # En degerli parcalar: plugin icerigi, base tag ve form hijacking
        # yollarini kapatir.
        self.assertIn("object-src 'none'", csp)
        self.assertIn("base-uri 'self'", csp)
        self.assertIn("form-action 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn("default-src 'self'", csp)

    def test_csp_gercek_kaynaklari_izin_eder(self):
        """Sitenin kullandigi CDN/font/GA kaynaklari engellenmemeli."""
        response = self.client.get('/')
        csp = response.headers['Content-Security-Policy']
        self.assertIn('https://cdn.jsdelivr.net', csp)
        self.assertIn('https://cdn.ckeditor.com', csp)
        self.assertIn('https://fonts.googleapis.com', csp)
        self.assertIn('https://fonts.gstatic.com', csp)
        self.assertIn('https://www.googletagmanager.com', csp)

    def test_referrer_policy_gonderilir(self):
        """Referrer-Policy Django'nun SecurityMiddleware'i tarafindan zaten
        gonderiliyor (varsayilan 'same-origin'); bizim middleware'imiz onu
        ustune yazmaz."""
        response = self.client.get('/')
        self.assertIn('Referrer-Policy', response.headers)
        self.assertTrue(response.headers['Referrer-Policy'])

    def test_permissions_policy_gonderilir(self):
        response = self.client.get('/')
        policy = response.headers.get('Permissions-Policy', '')
        self.assertIn('geolocation=()', policy)
        self.assertIn('camera=()', policy)
        self.assertIn('microphone=()', policy)

    def test_nosniff_gonderilir(self):
        response = self.client.get('/')
        self.assertEqual(
            response.headers.get('X-Content-Type-Options'), 'nosniff',
        )

    @override_settings(CSP_CONTENT="default-src 'none'")
    def test_csp_env_ile_uzerilir(self):
        """Politika env/ayar ile degistirilebilir olmali."""
        response = self.client.get('/')
        self.assertEqual(
            response.headers['Content-Security-Policy'], "default-src 'none'",
        )

    def test_site_version_basiigi_var(self):
        response = self.client.get('/')
        self.assertIn('X-Site-Version', response.headers)
        self.assertTrue(response.headers['X-Site-Version'])

    def test_deploy_id_basiigi_yoksa_eklenmez(self):
        """DEPLOY_ID dosyasi yoksa (yerel gelistirme) baslik eklenmemeli —
        yoksa 'bos' degeri CI dogrulamasini yaniltirdi."""
        from core import security_headers

        security_headers._read_deploy_id.cache_clear()
        with mock.patch.object(
            security_headers, '_read_deploy_id_uncached', return_value=''
        ):
            response = self.client.get('/')
        self.assertNotIn('X-Deploy-Id', response.headers)
        security_headers._read_deploy_id.cache_clear()

    def test_deploy_id_basiigi_dosyadan_okunur(self):
        """DEPLOY_ID dosyasi varsa baslikta sunucudaki kimlik yer alir.

        CI bunu kullanarak 'deploy gercekten ise yaradi mi' diye dogrular:
        canli sunucudaki kimlik, CI'in urettigi kimlikle esit olmali.
        """
        import os
        import tempfile

        from core import security_headers

        with tempfile.NamedTemporaryFile(
            'w', suffix='.deploy_id', delete=False, encoding='utf-8'
        ) as fh:
            fh.write('test-deploy-id-123\n')
            yol = fh.name
        try:
            security_headers._read_deploy_id.cache_clear()
            with mock.patch.object(
                security_headers,
                '_read_deploy_id_uncached',
                side_effect=lambda: open(yol, encoding='utf-8').read().strip()[:64],
            ):
                response = self.client.get('/')
            self.assertEqual(
                response.headers.get('X-Deploy-Id'), 'test-deploy-id-123',
            )
        finally:
            os.unlink(yol)
            security_headers._read_deploy_id.cache_clear()
