"""m2m aktivite sinyallerinin iliskinin HER IKI yonunde de calistigini kilitler.

Django m2m_changed'i iki yonden de tetikler:
    icerik.kaydedenler.add(user)          -> reverse=False
    user.kaydedilen_icerikler.add(icerik) -> reverse=True

Handler'lar uzun sure yalnizca duz yonu varsayiyordu; ters yonde pk_set hedef
id'lerini tasidigi icin User.objects.filter(pk__in=...) pk'si tesadufen esleseen
BASKA bir kullaniciyi getiriyor, sonra hedef FK'sina User atanmaya calisiliyordu.
Ciplak 'except:' bunu yuttugu icin hata gorunmuyor, aktivite sessizce hic
yazilmiyordu. Bu dosya o regresyonu geri getirmeyi imkansiz kilar.
"""
from django.contrib.auth.models import User
from django.test import TestCase

from posts.models import Aktivite, Icerik, Kategori, Yorum


class AktiviteM2MYonTestleri(TestCase):
    def setUp(self):
        self.kategori = Kategori.objects.create(isim="Beslenme")
        # DIKKAT: pk hizalamasi kasitli. Ters yonde eski kod pk_set'teki icerik
        # id'sini User id'si sanip yanlis kullaniciyi cekiyordu; iki tablonun
        # id'leri ortusmezse o hata testten kacar.
        self.sahip = User.objects.create_user(username="sahip", password="parola123")
        self.diger = User.objects.create_user(username="diger", password="parola123")
        self.icerik = Icerik.objects.create(
            baslik="Ters yon testi",
            yazi="govde metni",
            kategori=self.kategori,
            yazar=self.diger,
        )

    def _aktiviteler(self, tur):
        return Aktivite.objects.filter(user=self.sahip, tur=tur)

    # --- kayit -------------------------------------------------------------

    def test_kayit_duz_yonde_aktivite_yazar(self):
        self.icerik.kaydedenler.add(self.sahip)

        kayit = self._aktiviteler("kayit").get()
        self.assertEqual(kayit.icerik, self.icerik)

    def test_kayit_ters_yonde_aktivite_yazar(self):
        self.sahip.kaydedilen_icerikler.add(self.icerik)

        kayit = self._aktiviteler("kayit").get()
        self.assertEqual(kayit.icerik, self.icerik)
        self.assertEqual(kayit.user, self.sahip)

    def test_kayit_ters_yonde_geri_alinca_aktivite_silinir(self):
        self.sahip.kaydedilen_icerikler.add(self.icerik)
        self.sahip.kaydedilen_icerikler.remove(self.icerik)

        self.assertFalse(self._aktiviteler("kayit").exists())

    # --- icerik begenisi ---------------------------------------------------

    def test_icerik_begenisi_ters_yonde_aktivite_yazar(self):
        self.sahip.begendigi_icerikler.add(self.icerik)

        begeni = self._aktiviteler("begeni").get()
        self.assertEqual(begeni.icerik, self.icerik)
        self.assertIsNone(begeni.yorum)

    def test_icerik_begenisi_ters_yonde_geri_alinca_aktivite_silinir(self):
        self.sahip.begendigi_icerikler.add(self.icerik)
        self.sahip.begendigi_icerikler.remove(self.icerik)

        self.assertFalse(self._aktiviteler("begeni").exists())

    # --- yorum begenisi ----------------------------------------------------

    def test_yorum_begenisi_ters_yonde_aktivite_yazar(self):
        yorum = Yorum.objects.create(
            icerik=self.icerik, yazar=self.diger, mesaj="guzel yazi"
        )

        self.sahip.begendigi_yorumlar.add(yorum)

        begeni = self._aktiviteler("begeni").get()
        self.assertEqual(begeni.yorum, yorum)
        self.assertEqual(begeni.icerik, self.icerik)

    def test_yorum_begenisi_ters_yonde_geri_alinca_aktivite_silinir(self):
        yorum = Yorum.objects.create(
            icerik=self.icerik, yazar=self.diger, mesaj="guzel yazi"
        )
        self.sahip.begendigi_yorumlar.add(yorum)
        self.sahip.begendigi_yorumlar.remove(yorum)

        self.assertFalse(self._aktiviteler("begeni").exists())

    # --- toplu ekleme ------------------------------------------------------

    def test_ters_yonde_toplu_ekleme_her_icerik_icin_aktivite_yazar(self):
        ikinci = Icerik.objects.create(
            baslik="Ikinci icerik",
            yazi="govde metni",
            kategori=self.kategori,
            yazar=self.diger,
        )

        self.sahip.kaydedilen_icerikler.add(self.icerik, ikinci)

        self.assertEqual(self._aktiviteler("kayit").count(), 2)
