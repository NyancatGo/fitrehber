"""Throttle yardımcıları.

DRF'de `throttle_scope` sınıf düzeyinde tanımlanır ve **tüm** HTTP metotlarına
uygulanır. FitRehber API'sinde hem herkese açık okuma hem de kimlik doğrulamalı
yazma yapan karma görünümler var (ör. `YorumListesi`: GET herkese açık, POST
yazma; `ProfilDetay`: GET herkese açık, PATCH yazma). Sınıf düzeyi bir scope
tanımlamak okuma tarafını da kısıtlar ve meşru kullanıcıyı 429 ile cezalandırır.

`WriteScopedThrottleMixin` bu yüzden scope'u yalnızca yazma metotlarına uygular.
"""

from rest_framework.throttling import ScopedRateThrottle


class WriteScopedThrottleMixin:
    """Throttle'u sadece yazma metotlarına (POST/PUT/PATCH/DELETE) uygular.

    Kullanım:
        class Oyun(WriteScopedThrottleMixin, APIView):
            throttle_scope = 'beslenme_yaz'
    """

    write_methods = ('POST', 'PUT', 'PATCH', 'DELETE')

    def get_throttles(self):
        # Okuma metotlarında throttle yok: herkese açık listeler (yorumlar,
        # profil içerikleri) limitlenmemeli.
        if self.request.method in self.write_methods and getattr(
            self, 'throttle_scope', None
        ):
            return [ScopedRateThrottle()]
        return []
