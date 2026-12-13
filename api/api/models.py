from django.db import models
from django.contrib.auth.models import User

# WEB (posts app) ile ortak yayin durumu degerleri. Moderasyon paneli
# icerik/yorum durumunu degistirir; API yalniz 'yayinda' olanlari servis eder.
YAYIN_DURUMU_YAYINDA = 'yayinda'

class Kategori(models.Model):
    isim = models.CharField(max_length=100)
    class Meta:
        managed = False
        db_table = 'posts_kategori'
    def __str__(self):
        return self.isim

class Rozet(models.Model):
    key = models.SlugField(max_length=50, unique=True)
    isim = models.CharField(max_length=100)
    ikon = models.CharField(max_length=20, default='star')
    aciklama = models.CharField(max_length=255, blank=True, default='')
    hedef_soru = models.PositiveIntegerField(default=0)
    hedef_yorum = models.PositiveIntegerField(default=0)
    hedef_begeni = models.PositiveIntegerField(default=0)
    aktif = models.BooleanField(default=True)
    sira = models.PositiveIntegerField(default=100)
    class Meta:
        managed = False
        db_table = 'posts_rozet'
        ordering = ['sira', 'id']
    def __str__(self):
        return self.isim


# --- ROZET ESIKLERI (TEK KAYNAK: posts_rozet tablosu) ---
# WEB seed migration'i (0027) yerlesik 6 rozeti DB'ye yazar; asagidaki
# sabitler yalnizca tablo bos/erisilemez oldugunda devreye giren guvenli
# varsayilanlardir. WEB'deki posts.models.rozet_hedefleri() ile birebir ayni.
ROZET_VARSAYILAN_HEDEFLER = {
    'ilk_adim': {'soru': 1},
    'aktif': {'soru': 10, 'yorum': 15, 'begeni': 20},
    'begenme': {'begeni': 200},
    'populer': {'soru': 100},
    'konuskan': {'yorum': 150},
    'vip': {'soru': 300, 'yorum': 450, 'begeni': 600},
}
BUILTIN_ROZET_KEYS = tuple(ROZET_VARSAYILAN_HEDEFLER)


def rozet_hedefleri():
    """Yerlesik rozet esiklerini DB'den okur; kayit yoksa sabitlere duser."""
    hedefler = {key: dict(degerler) for key, degerler in ROZET_VARSAYILAN_HEDEFLER.items()}
    try:
        for rozet in Rozet.objects.filter(key__in=BUILTIN_ROZET_KEYS):
            db_hedef = {}
            if rozet.hedef_soru > 0:
                db_hedef['soru'] = rozet.hedef_soru
            if rozet.hedef_yorum > 0:
                db_hedef['yorum'] = rozet.hedef_yorum
            if rozet.hedef_begeni > 0:
                db_hedef['begeni'] = rozet.hedef_begeni
            if db_hedef:
                hedefler[rozet.key] = db_hedef
    except Exception:
        # Tablo henuz olusmadiysa sabitlerle devam et.
        pass
    return hedefler

class Icerik(models.Model):
    baslik = models.CharField(max_length=200)
    # SEO dostu URL parcasi (WEB 0024_icerik_slug). WEB tarafinda uretilir.
    slug = models.SlugField(max_length=220, blank=True, null=True)
    yazi = models.TextField()
    resim = models.CharField(max_length=100, blank=True, null=True)
    tur = models.CharField(max_length=10)
    tarih = models.DateTimeField()
    yazar = models.ForeignKey(User, models.DO_NOTHING)
    kategori = models.ForeignKey(Kategori, models.DO_NOTHING, blank=True, null=True)
    # Moderasyon alanlari (WEB 0026). DB kolonlarinin DB-level default'u YOK;
    # mirror'da tanimli olmazlarsa API INSERT'leri strict modda patlar.
    durum = models.CharField(max_length=20, default=YAYIN_DURUMU_YAYINDA)
    moderasyon_notu = models.TextField(blank=True, default='')
    class Meta:
        managed = False
        db_table = 'posts_icerik'
    def __str__(self):
        return self.baslik

class Yorum(models.Model):
    mesaj = models.TextField()
    tarih = models.DateTimeField()
    icerik = models.ForeignKey(Icerik, models.DO_NOTHING)
    yazar = models.ForeignKey(User, models.DO_NOTHING)
    parent = models.ForeignKey('self', models.DO_NOTHING, blank=True, null=True)
    depth = models.IntegerField()
    # Moderasyon alanlari (WEB 0026) — bkz. Icerik'teki not.
    durum = models.CharField(max_length=20, default=YAYIN_DURUMU_YAYINDA)
    moderasyon_notu = models.TextField(blank=True, default='')
    class Meta:
        managed = False
        db_table = 'posts_yorum'

    def save(self, *args, **kwargs):
        if self.parent_id:
            if self.parent_id == self.id:
                self.parent_id = None
                self.depth = 0
            else:
                parent_depth = self.__class__.objects.filter(
                    id=self.parent_id,
                ).values_list('depth', flat=True).first()
                self.depth = (parent_depth or 0) + 1
        else:
            self.depth = 0
        super().save(*args, **kwargs)

class YorumBegenenler(models.Model):
    yorum = models.ForeignKey(Yorum, models.DO_NOTHING)
    user = models.ForeignKey(User, models.DO_NOTHING)

    class Meta:
        managed = False
        db_table = 'posts_yorum_begenenler'

class Profil(models.Model):
    hakkinda = models.TextField(blank=True)
    user = models.OneToOneField(User, models.DO_NOTHING)
    is_banned = models.IntegerField()
    foto = models.CharField(max_length=100, blank=True, null=True)
    cinsiyet = models.CharField(max_length=1, blank=True, default='B')
    boy = models.DecimalField(max_digits=5, decimal_places=1, blank=True, null=True)
    kilo = models.DecimalField(max_digits=5, decimal_places=1, blank=True, null=True)
    hedef_kilo = models.DecimalField(max_digits=5, decimal_places=1, blank=True, null=True)
    baslangic_kilo = models.DecimalField(max_digits=5, decimal_places=1, blank=True, null=True)
    fitness_hedefi = models.CharField(max_length=200, blank=True, default='')
    dogum_tarihi = models.DateField(blank=True, null=True)
    is_onboarded = models.BooleanField(default=False)
    # Mobil su tuketim hedefi (ml). NULL ise mobil kilo*35 formulu kullanir.
    gunluk_su_hedefi_ml = models.PositiveIntegerField(blank=True, null=True)
    timeout_until = models.DateTimeField(blank=True, null=True)
    class Meta:
        managed = False
        db_table = 'posts_profil'


class MobileOAuthCode(models.Model):
    id = models.BigAutoField(primary_key=True)
    code = models.CharField(max_length=100, unique=True)
    user = models.ForeignKey(User, models.DO_NOTHING)
    state = models.CharField(max_length=128)
    code_challenge = models.CharField(max_length=128)
    created_at = models.DateTimeField()

    class Meta:
        managed = False
        db_table = 'posts_mobileoauthcode'


class GunlukAktivite(models.Model):
    user = models.ForeignKey(User, models.DO_NOTHING)
    tarih = models.DateField()
    sure_dk = models.IntegerField()

    class Meta:
        managed = False
        db_table = 'posts_gunlukaktivite'
        unique_together = (('user', 'tarih'),)

class GunlukBeslenmeSu(models.Model):
    user = models.ForeignKey(User, models.DO_NOTHING)
    tarih = models.DateField()
    su_ml = models.IntegerField(default=0)
    kalori_kcal = models.IntegerField(default=0)
    protein_g = models.DecimalField(max_digits=5, decimal_places=1, default=0.0)
    karbonhidrat_g = models.DecimalField(max_digits=5, decimal_places=1, default=0.0)
    yag_g = models.DecimalField(max_digits=5, decimal_places=1, default=0.0)

    class Meta:
        managed = False
        db_table = 'posts_gunlukbeslenmesu'
        unique_together = (('user', 'tarih'),)

class Besin(models.Model):
    isim = models.CharField(max_length=150)
    # WEB 0029: mobil arama TR+EN isimde eşleşsin diye.
    isim_ingilizce = models.CharField(max_length=120, blank=True, default='')
    marka = models.CharField(max_length=100, blank=True, null=True)
    barkod = models.CharField(max_length=50, blank=True, null=True)
    # WEB 0029: mobil yerel kaydı sunucu kaydına bağlayan stabil çapraz-sistem anahtarı.
    kaynak_id = models.CharField(max_length=64, blank=True, null=True)
    kalori_100g = models.IntegerField()
    protein_100g = models.DecimalField(max_digits=5, decimal_places=1)
    karbonhidrat_100g = models.DecimalField(max_digits=5, decimal_places=1)
    yag_100g = models.DecimalField(max_digits=5, decimal_places=1)
    # WEB 0029: mikro besinler (g/mg per 100g). Eski kayıtlarda NULL olabilir.
    sodyum_100g = models.DecimalField(max_digits=7, decimal_places=1, blank=True, null=True)
    potasyum_100g = models.DecimalField(max_digits=7, decimal_places=1, blank=True, null=True)
    kolesterol_100g = models.DecimalField(max_digits=7, decimal_places=1, blank=True, null=True)
    lif_100g = models.DecimalField(max_digits=7, decimal_places=1, blank=True, null=True)
    seker_100g = models.DecimalField(max_digits=7, decimal_places=1, blank=True, null=True)
    doymus_yag_100g = models.DecimalField(max_digits=7, decimal_places=1, blank=True, null=True)
    is_verified = models.BooleanField(default=False)
    # WEB 0029: senkron delta anahtarı — mobil ?since= ile değişenleri çeker.
    updated_at = models.DateTimeField(blank=True, null=True)

    quality_score = models.PositiveSmallIntegerField(default=0)
    quality_status = models.CharField(max_length=20, default='needs_review')
    source_type = models.CharField(max_length=30, default='manual')

    class Meta:
        managed = False
        db_table = 'posts_besin'

    def __str__(self):
        return self.isim


class BesinAlias(models.Model):
    besin = models.ForeignKey(Besin, models.DO_NOTHING, related_name='aliases')
    isim = models.CharField(max_length=160)
    normalized = models.CharField(max_length=180)
    source = models.CharField(max_length=30, default='auto')
    created_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'posts_besinalias'


class BesinKaynakKaydi(models.Model):
    source_type = models.CharField(max_length=30)
    source_id = models.CharField(max_length=80)
    barkod = models.CharField(max_length=50, blank=True, null=True)
    isim = models.CharField(max_length=180)
    marka = models.CharField(max_length=120, blank=True, default='')
    raw_payload = models.JSONField(default=dict)
    normalized_payload = models.JSONField(default=dict)
    quality_score = models.PositiveSmallIntegerField(default=0)
    quality_status = models.CharField(max_length=20, default='needs_review')
    quality_issues = models.JSONField(default=list, blank=True)
    durum = models.CharField(max_length=20, default='staged')
    besin = models.ForeignKey(Besin, models.DO_NOTHING, null=True, blank=True, related_name='kaynak_kayitlari')
    submitted_by = models.ForeignKey(User, models.DO_NOTHING, null=True, blank=True, related_name='+')
    submitted_from = models.CharField(max_length=20, blank=True, default='')
    reviewed_by = models.ForeignKey(User, models.DO_NOTHING, null=True, blank=True, related_name='+')
    reviewed_at = models.DateTimeField(blank=True, null=True)
    review_note = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(blank=True, null=True)
    updated_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'posts_besinkaynakkaydi'
        unique_together = (('source_type', 'source_id'),)


class BesinAramaLog(models.Model):
    user = models.ForeignKey(User, models.DO_NOTHING, blank=True, null=True)
    query = models.CharField(max_length=160)
    normalized_query = models.CharField(max_length=180)
    result_count = models.PositiveSmallIntegerField(default=0)
    top_result = models.ForeignKey(Besin, models.DO_NOTHING, blank=True, null=True, related_name='+')
    source = models.CharField(max_length=20, default='api')
    created_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'posts_besinaramalog'

class BesinPorsiyon(models.Model):
    besin = models.ForeignKey(Besin, models.DO_NOTHING, related_name='porsiyonlar')
    isim = models.CharField(max_length=50)
    gram_esdegeri = models.DecimalField(max_digits=6, decimal_places=1)
    varsayilan = models.BooleanField(default=False)
    sira = models.PositiveSmallIntegerField(default=100)

    class Meta:
        managed = False
        db_table = 'posts_besinporsiyon'
        ordering = ['sira', 'id']

    def __str__(self):
        return f"{self.besin.isim} - {self.isim} ({self.gram_esdegeri}g)"


class OgunKaydi(models.Model):
    user = models.ForeignKey(User, models.DO_NOTHING)
    tarih = models.DateField()
    ogun_tipi = models.CharField(max_length=15)
    besin = models.ForeignKey(Besin, models.DO_NOTHING, blank=True, null=True)
    porsiyon = models.ForeignKey(BesinPorsiyon, models.DO_NOTHING, blank=True, null=True)
    besin_isim = models.CharField(max_length=150)
    miktar = models.DecimalField(max_digits=6, decimal_places=1)
    miktar_birimi = models.CharField(max_length=20, default='g')
    kalori = models.IntegerField()
    protein = models.DecimalField(max_digits=5, decimal_places=1)
    karbonhidrat = models.DecimalField(max_digits=5, decimal_places=1)
    yag = models.DecimalField(max_digits=5, decimal_places=1)

    class Meta:
        managed = False
        db_table = 'posts_ogunkaydi'

class Aktivite(models.Model):
    user = models.ForeignKey(User, models.DO_NOTHING)
    tur = models.CharField(max_length=10)
    icerik = models.ForeignKey(Icerik, models.DO_NOTHING, blank=True, null=True)
    yorum = models.ForeignKey(Yorum, models.DO_NOTHING, blank=True, null=True)
    detay = models.CharField(max_length=255, blank=True)
    tarih = models.DateTimeField()

    class Meta:
        managed = False
        db_table = 'posts_aktivite'
        ordering = ['-tarih']

class IcerikKaydedenler(models.Model):
    icerik = models.ForeignKey(Icerik, models.DO_NOTHING)
    user = models.ForeignKey(User, models.DO_NOTHING)
    class Meta:
        managed = False
        db_table = 'posts_icerik_kaydedenler'
        unique_together = (('icerik', 'user'),)

class IcerikBegenenler(models.Model):
    icerik = models.ForeignKey(Icerik, models.DO_NOTHING)
    user = models.ForeignKey(User, models.DO_NOTHING)
    class Meta:
        managed = False
        db_table = 'posts_icerik_begenenler'
        unique_together = (('icerik', 'user'),)
