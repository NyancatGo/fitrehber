import logging

from decimal import Decimal
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import models
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.text import slugify

logger = logging.getLogger(__name__)

ROZET_HEDEFLERI_CACHE_KEY = 'fitrehber_rozet_hedefleri'
OZEL_ROZETLER_CACHE_KEY = 'fitrehber_ozel_rozetler'
ROZET_CACHE_TIMEOUT = 300  # 5 dakika

# Turkce karakterler slugify'da kaybolmasin diye once ASCII karsiliklarina cevrilir
# (ozellikle 'ı' NFKD ile decompose olmadigi icin slugify onu tamamen siler).
TURKCE_KARAKTER_MAP = str.maketrans('çğıöşüÇĞİÖŞÜ', 'cgiosuCGIOSU')

def turkce_slugify(text):
    return slugify(str(text or '').translate(TURKCE_KARAKTER_MAP))[:200]

TUR_SECENEKLERI = (
    ('haber', 'Haber / Blog Yazısı'),
    ('soru', 'Forum Sorusu'),
)

CINSIYET_SECENEKLERI = (
    ('E', 'Erkek'),
    ('K', 'Kadın'),
    ('B', 'Belirtmek istemiyorum'),
)

YAYIN_DURUMU_YAYINDA = 'yayinda'
YAYIN_DURUMU_INCELEMEDE = 'incelemede'
YAYIN_DURUMU_GIZLI = 'gizli'
YAYIN_DURUMU_ARSIV = 'arsiv'

YAYIN_DURUMU_SECENEKLERI = (
    (YAYIN_DURUMU_YAYINDA, 'Yayinda'),
    (YAYIN_DURUMU_INCELEMEDE, 'Incelemede'),
    (YAYIN_DURUMU_GIZLI, 'Gizli'),
    (YAYIN_DURUMU_ARSIV, 'Arsiv'),
)


class PublishedManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(durum=YAYIN_DURUMU_YAYINDA)

class GunlukAktivite(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='gunluk_aktiviteler')
    tarih = models.DateField(default=timezone.now)
    sure_dk = models.IntegerField(default=0)  # Dakika cinsinden süre

    class Meta:
        unique_together = ('user', 'tarih')
        verbose_name_plural = "Günlük Aktiviteler"
        indexes = [
            models.Index(fields=['user', 'tarih']),
            models.Index(fields=['tarih']),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.tarih} ({self.sure_dk} dk)"

class Aktivite(models.Model):
    TUR_ACTIVITY = (
        ('icerik', 'İçerik Paylaşımı'),
        ('yorum', 'Yorum Yapma'),
        ('begeni', 'Yorum Beğenme'),
        ('kayit', 'İçerik Kaydetme'),        
        ('rozet', 'Rozet Kazanma'),
    )

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='aktiviteler')
    tur = models.CharField(max_length=10, choices=TUR_ACTIVITY)
    
    # Hangi objeyle ilgili? (GenericForeignKey yerine explicit FK daha basit)
    icerik = models.ForeignKey('Icerik', on_delete=models.CASCADE, null=True, blank=True)
    yorum = models.ForeignKey('Yorum', on_delete=models.CASCADE, null=True, blank=True)
    
    detay = models.CharField(max_length=255, blank=True) # "Yeni gönderi oluşturdun"
    tarih = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-tarih']

    def __str__(self):
        return f"{self.user.username} - {self.tur}"

class Kategori(models.Model):
    isim = models.CharField(max_length=100, unique=True, verbose_name="Kategori Adı")

    class Meta:
        verbose_name = "Kategori"
        verbose_name_plural = "Kategoriler"

    def __str__(self):
        return self.isim

class Rozet(models.Model):
    IKON_SECENEKLERI = [
        ('target', 'Hedef'),
        ('star', 'Yildiz'),
        ('heart', 'Kalp'),
        ('chat', 'Sohbet'),
        ('flame', 'Alev'),
        ('crown', 'Tac'),
    ]
    key = models.SlugField(max_length=50, unique=True, help_text='Benzersiz kod, orn: gece_kusu')
    isim = models.CharField(max_length=100, help_text='Ekranda gorunen ad')
    ikon = models.CharField(max_length=20, choices=IKON_SECENEKLERI, default='star')
    aciklama = models.CharField(max_length=255, blank=True, default='')
    hedef_soru = models.PositiveIntegerField(default=0, help_text='Gerekli soru sayisi (0 = sart degil)')
    hedef_yorum = models.PositiveIntegerField(default=0, help_text='Gerekli yorum sayisi (0 = sart degil)')
    hedef_begeni = models.PositiveIntegerField(default=0, help_text='Gerekli begeni sayisi (0 = sart degil)')
    aktif = models.BooleanField(default=True)
    sira = models.PositiveIntegerField(default=100, help_text='Kucuk sayi once gosterilir')

    class Meta:
        ordering = ['sira', 'id']
        verbose_name = 'Rozet'
        verbose_name_plural = 'Rozetler'

    def __str__(self):
        return self.isim

    def save(self, *args, **kwargs):
        cache.delete(ROZET_HEDEFLERI_CACHE_KEY)
        cache.delete(OZEL_ROZETLER_CACHE_KEY)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        cache.delete(ROZET_HEDEFLERI_CACHE_KEY)
        cache.delete(OZEL_ROZETLER_CACHE_KEY)
        super().delete(*args, **kwargs)

class Icerik(models.Model):
    baslik = models.CharField(max_length=200)
    # SEO dostu URL parcasi. Bir kez uretildikten sonra degismez (linkler kirilmasin).
    slug = models.SlugField(max_length=220, unique=True, null=True, blank=True)
    yazi = models.TextField()
    resim = models.ImageField(upload_to='icerik_resimleri/', blank=True, null=True)
    yazar = models.ForeignKey(User, on_delete=models.CASCADE)
    kategori = models.ForeignKey(Kategori, on_delete=models.SET_NULL, null=True)
    tur = models.CharField(max_length=10, choices=TUR_SECENEKLERI, default='haber')
    tarih = models.DateTimeField(auto_now_add=True)
    kaydedenler = models.ManyToManyField(User, related_name='kaydedilen_icerikler', blank=True)
    begenenler = models.ManyToManyField(User, related_name='begendigi_icerikler', blank=True)
    durum = models.CharField(
        max_length=20,
        choices=YAYIN_DURUMU_SECENEKLERI,
        default=YAYIN_DURUMU_YAYINDA,
        db_index=True,
    )
    moderasyon_notu = models.TextField(blank=True, default='')
    durum_guncelleyen = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='durum_guncelledigi_icerikler',
    )
    durum_guncelleme_tarihi = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=['durum', 'tur', '-tarih'], name='posts_icerik_pub_idx'),
        ]

    objects = models.Manager()
    published = PublishedManager()

    @property
    def yayinda_mi(self):
        return self.durum == YAYIN_DURUMU_YAYINDA

    @cached_property
    def kapak_fotografi(self):
        """Kapak fotoğrafı: Önce yüklenen resim, yoksa yazı içindeki ilk <img>."""
        if self.resim:
            return self.resim.url
        import re
        match = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', self.yazi)
        if match:
            return match.group(1)
        return None

    @cached_property
    def mizanpajli_ozet(self):
        """CKEditor'den gelen HTML'i temizleyip anasayfa için temiz bir özet döner."""
        import re
        import html
        metin = self.yazi
        # 1. <style>...</style> ve <script>...</script> bloklarını tamamen sil
        metin = re.sub(r'<style[^>]*>.*?</style>', '', metin, flags=re.DOTALL | re.IGNORECASE)
        metin = re.sub(r'<script[^>]*>.*?</script>', '', metin, flags=re.DOTALL | re.IGNORECASE)
        # 2. Kalan HTML etiketlerini sil
        temiz_metin = re.sub(r'<[^>]+>', '', metin)
        # 3. HTML entityleri (&nbsp; gibi) temiz metne çevir
        temiz_metin = html.unescape(temiz_metin)
        # 4. Fazla boşlukları ve satır başlarını temizle
        temiz_metin = " ".join(temiz_metin.split())
        return temiz_metin

    def _unique_slug(self):
        base = turkce_slugify(self.baslik) or 'icerik'
        slug = base
        counter = 2
        qs = Icerik.objects.exclude(pk=self.pk) if self.pk else Icerik.objects.all()
        while qs.filter(slug=slug).exists():
            slug = f"{base}-{counter}"
            counter += 1
        return slug

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = self._unique_slug()
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        if self.slug:
            url_name = 'soru_detay' if self.tur == 'soru' else 'makale_detay'
            return reverse(url_name, args=[self.slug])
        return reverse('detay', args=[self.id])

    def __str__(self):
        return self.baslik

class Yorum(models.Model):
    icerik = models.ForeignKey(Icerik, related_name='yorumlar', on_delete=models.CASCADE)
    yazar = models.ForeignKey(User, on_delete=models.CASCADE, related_name='yazdigi_yorumlar')
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.CASCADE, related_name='yanitlar')
    depth = models.IntegerField(default=0)
    mesaj = models.TextField()
    tarih = models.DateTimeField(auto_now_add=True)
    
    begenenler = models.ManyToManyField(User, related_name='begendigi_yorumlar', blank=True)
    durum = models.CharField(
        max_length=20,
        choices=YAYIN_DURUMU_SECENEKLERI,
        default=YAYIN_DURUMU_YAYINDA,
        db_index=True,
    )
    moderasyon_notu = models.TextField(blank=True, default='')
    durum_guncelleyen = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='durum_guncelledigi_yorumlar',
    )
    durum_guncelleme_tarihi = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=['icerik', 'durum', 'parent'], name='posts_yorum_tree_idx'),
        ]

    objects = models.Manager()
    published = PublishedManager()

    @property
    def yayinda_mi(self):
        return self.durum == YAYIN_DURUMU_YAYINDA

    def published_replies(self):
        return self.yanitlar.filter(durum=YAYIN_DURUMU_YAYINDA).select_related('yazar__profil')

    def __str__(self):
        return f"{self.yazar.username} - {self.icerik.baslik}"

    def save(self, *args, **kwargs):
        if self.icerik_id:
            cache.delete(f'yorum_reply_counts_{self.icerik_id}')
        if self.parent_id:
            if self.parent_id == self.id:
                self.parent_id = None
                self.depth = 0
            else:
                parent_depth = None
                if self.parent is not None:
                    parent_depth = self.parent.depth
                if parent_depth is None:
                    parent_depth = self.__class__.objects.filter(id=self.parent_id).values_list('depth', flat=True).first()
                self.depth = (parent_depth or 0) + 1
        else:
            self.depth = 0
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.icerik_id:
            cache.delete(f'yorum_reply_counts_{self.icerik_id}')
        super().delete(*args, **kwargs)

    @classmethod
    def get_reply_counts_map(cls, icerik_id):
        """Bu içeriğe ait tüm yayınlanmış yorumların alt yanıt sayılarını TEK SORGUDAN çıkarır."""
        all_comments = list(
            cls.objects.filter(icerik_id=icerik_id, durum=YAYIN_DURUMU_YAYINDA)
            .values_list('id', 'parent_id')
        )
        children_map = {}
        for comment_id, parent_id in all_comments:
            if parent_id not in children_map:
                children_map[parent_id] = []
            children_map[parent_id].append(comment_id)

        computed_map = {}
        def _get_sub_count(cid):
            if cid in computed_map:
                return computed_map[cid]
            c = 0
            for child_id in children_map.get(cid, []):
                c += 1 + _get_sub_count(child_id)
            computed_map[cid] = c
            return c

        for comment_id, _ in all_comments:
            _get_sub_count(comment_id)

        return computed_map

    def total_replies(self):
        """
        Yorumun altındaki toplam yanıt sayısını hesaplar.
        Aynı içerikteki tüm yorumlar için tek sorgu atıp cache veya haritadan döner.
        """
        if hasattr(self, '_reply_count'):
            return self._reply_count

        cache_key = f'yorum_reply_counts_{self.icerik_id}'
        counts_map = cache.get(cache_key)
        if counts_map is None:
            counts_map = self.__class__.get_reply_counts_map(self.icerik_id)
            cache.set(cache_key, counts_map, timeout=300)

        val = counts_map.get(self.id, 0)
        self._reply_count = val
        return val

class Profil(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profil')
    foto = models.ImageField(upload_to='profil_fotograflari/', blank=True, null=True)
    hakkinda = models.TextField(max_length=500, blank=True, default="Merhaba, ben spor ve sağlıklı yaşam tutkunuyum!")

    # Biyometrik Alanlar
    cinsiyet = models.CharField(max_length=1, choices=CINSIYET_SECENEKLERI, default='B', verbose_name="Cinsiyet")
    boy = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True, verbose_name="Boy (cm)")
    kilo = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True, verbose_name="Kilo (kg)")
    hedef_kilo = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True, verbose_name="Hedef Kilo (kg)")
    # Hedef belirlendigi/degistirildigi an kullanicinin o anki kilosu;
    # ilerleme cubugunun "0%" referansi. hedef_kilo degisirse otomatik resetlenir.
    baslangic_kilo = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True, verbose_name="Hedef İçin Başlangıç Kilosu (kg)")
    fitness_hedefi = models.CharField(max_length=200, blank=True, default="", verbose_name="Fitness Hedefi")
    dogum_tarihi = models.DateField(null=True, blank=True, verbose_name="Doğum Tarihi")
    is_onboarded = models.BooleanField(default=False)

    # Kullanici tarafindan ozellestirilebilen gunluk su hedefi (ml).
    # NULL veya 0 ise mobil tarafta kilo×35 ml formulu kullanilir.
    gunluk_su_hedefi_ml = models.PositiveIntegerField(
        null=True, blank=True,
        verbose_name="Günlük Su Hedefi (ml)",
        help_text="Boş bırakılırsa kilo × 35 ml formülü kullanılır.",
    )

    # Yönetimsel Alanlar
    is_banned = models.BooleanField(default=False)
    timeout_until = models.DateTimeField(null=True, blank=True)

    def save(self, *args, **kwargs):
        # baslangic_kilo otomatik yonetimi:
        #   - hedef_kilo degistirildi/yeni set edildi → baslangic_kilo = mevcut kilo (RESET)
        #   - hedef_kilo aynı kaldı, sadece kilo guncellendi → baslangic_kilo dokunulmaz
        #   - mevcut kayitlarda baslangic_kilo NULL ise ve kilo dolu ise doldur
        update_fields = kwargs.get('update_fields')
        check_target = update_fields is None or 'hedef_kilo' in update_fields
        if check_target and self.pk:
            try:
                eski = Profil.objects.only('hedef_kilo').get(pk=self.pk)
                if eski.hedef_kilo != self.hedef_kilo and self.hedef_kilo is not None:
                    self.baslangic_kilo = self.kilo
            except Profil.DoesNotExist:
                pass
        else:
            # Ilk kayit (yeni onboarding) — hedef set ediliyorsa baslangic = kilo
            if self.hedef_kilo is not None and self.baslangic_kilo is None:
                self.baslangic_kilo = self.kilo
        # Eski kayitlar icin geri uyumluluk: baslangic_kilo NULL ise kilo'yu kopyala
        if self.baslangic_kilo is None and self.kilo is not None and self.hedef_kilo is not None:
            self.baslangic_kilo = self.kilo
        super().save(*args, **kwargs)

    def __str__(self):
        return self.user.username


class MobileOAuthCode(models.Model):
    code = models.CharField(max_length=100, unique=True, verbose_name="Mobil OAuth Kodu")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='mobile_oauth_codes')
    state = models.CharField(max_length=128, db_index=True, verbose_name="Mobil OAuth State")
    code_challenge = models.CharField(max_length=128, verbose_name="PKCE Code Challenge")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Oluşturulma Tarihi")

    class Meta:
        verbose_name = "Mobil OAuth Kodu"
        verbose_name_plural = "Mobil OAuth Kodları"
        indexes = [
            models.Index(fields=['created_at'], name='posts_mobileoauth_created_idx'),
            models.Index(fields=['user', 'state'], name='posts_moauth_user_state_idx'),
        ]

    def __str__(self):
        return f"{self.user_id} - {self.created_at:%Y-%m-%d %H:%M:%S}"


KAYNAK_TIPI_MANUAL = 'manual'
KAYNAK_TIPI_SEED = 'seed'
KAYNAK_TIPI_OPENFOODFACTS = 'openfoodfacts'
KAYNAK_TIPI_USDA = 'usda'
KAYNAK_TIPI_TURKOMP = 'turkomp'

KAYNAK_TIPI_SECENEKLERI = (
    (KAYNAK_TIPI_MANUAL, 'Manual'),
    (KAYNAK_TIPI_SEED, 'Seed'),
    (KAYNAK_TIPI_OPENFOODFACTS, 'OpenFoodFacts'),
    (KAYNAK_TIPI_USDA, 'USDA FoodData Central'),
    (KAYNAK_TIPI_TURKOMP, 'TurKomp'),
)

BESIN_KALITE_DOGRULANMIS = 'verified'
BESIN_KALITE_IYI = 'good'
BESIN_KALITE_INCELEME = 'needs_review'
BESIN_KALITE_RED = 'rejected'

BESIN_KALITE_SECENEKLERI = (
    (BESIN_KALITE_DOGRULANMIS, 'Dogrulanmis'),
    (BESIN_KALITE_IYI, 'Iyi'),
    (BESIN_KALITE_INCELEME, 'Inceleme Gerekiyor'),
    (BESIN_KALITE_RED, 'Reddedildi'),
)

KAYNAK_KAYDI_BEKLEMEDE = 'staged'
KAYNAK_KAYDI_INCELEME = 'needs_review'
KAYNAK_KAYDI_AKTARILDI = 'promoted'
KAYNAK_KAYDI_RED = 'rejected'

KAYNAK_KAYDI_DURUM_SECENEKLERI = (
    (KAYNAK_KAYDI_BEKLEMEDE, 'Beklemede'),
    (KAYNAK_KAYDI_INCELEME, 'Inceleme Gerekiyor'),
    (KAYNAK_KAYDI_AKTARILDI, 'Aktarildi'),
    (KAYNAK_KAYDI_RED, 'Reddedildi'),
)

KALITE_BAYRAGI_AKTIF = 'active'
KALITE_BAYRAGI_YOK_SAY = 'ignored'
KALITE_BAYRAGI_COZULDU = 'resolved'

KALITE_BAYRAGI_DURUM_SECENEKLERI = (
    (KALITE_BAYRAGI_AKTIF, 'Aktif'),
    (KALITE_BAYRAGI_YOK_SAY, 'Yok Sayildi'),
    (KALITE_BAYRAGI_COZULDU, 'Cozuldu'),
)


class Besin(models.Model):
    isim = models.CharField(max_length=150, verbose_name="Besin Adı")
    # İngilizce ad: mobil arama hem TR hem EN isimde eşleştirir (parite).
    isim_ingilizce = models.CharField(max_length=120, blank=True, default='', verbose_name="İngilizce Ad")
    marka = models.CharField(max_length=100, blank=True, null=True, verbose_name="Marka / Üretici")
    barkod = models.CharField(max_length=50, blank=True, null=True, unique=True, verbose_name="Barkod No")
    # Kaynak ID: besinin geldiği dış kaynağın benzersiz kimliği (mobil JSON id /
    # OpenFoodFacts barkodu). WEB ile mobil arasındaki STABİL eşleştirme
    # anahtarıdır; senkronda mobil yerel kaydı bu değerle sunucu kaydına bağlar.
    # Elle eklenen besinlerde NULL kalır (yalnız import edilenlerde dolu).
    kaynak_id = models.CharField(
        max_length=64, null=True, blank=True, unique=True, db_index=True,
        verbose_name="Kaynak ID",
    )
    kalori_100g = models.IntegerField(verbose_name="Kalori (kcal/100g)")
    protein_100g = models.DecimalField(max_digits=5, decimal_places=1, verbose_name="Protein (g/100g)")
    karbonhidrat_100g = models.DecimalField(max_digits=5, decimal_places=1, verbose_name="Karb (g/100g)")
    yag_100g = models.DecimalField(max_digits=5, decimal_places=1, verbose_name="Yağ (g/100g)")
    # Mikro besinler (g veya mg / 100g). Eski/elle eklenen kayıtlarda NULL olabilir.
    # max_digits=7: sodyum gibi yüksek değerler (örn. 20338 mg/100g) sığsın.
    sodyum_100g = models.DecimalField(max_digits=7, decimal_places=1, null=True, blank=True, verbose_name="Sodyum (mg/100g)")
    potasyum_100g = models.DecimalField(max_digits=7, decimal_places=1, null=True, blank=True, verbose_name="Potasyum (mg/100g)")
    kolesterol_100g = models.DecimalField(max_digits=7, decimal_places=1, null=True, blank=True, verbose_name="Kolesterol (mg/100g)")
    lif_100g = models.DecimalField(max_digits=7, decimal_places=1, null=True, blank=True, verbose_name="Lif (g/100g)")
    seker_100g = models.DecimalField(max_digits=7, decimal_places=1, null=True, blank=True, verbose_name="Şeker (g/100g)")
    doymus_yag_100g = models.DecimalField(max_digits=7, decimal_places=1, null=True, blank=True, verbose_name="Doymuş Yağ (g/100g)")
    is_verified = models.BooleanField(default=False, verbose_name="Onaylı Besin")
    # Senkron için: her değişiklikte güncellenir; mobil ?since= ile delta çeker.
    updated_at = models.DateTimeField(auto_now=True, db_index=True, verbose_name="Güncellenme")

    quality_score = models.PositiveSmallIntegerField(default=0, db_index=True, verbose_name="Kalite Skoru")
    quality_status = models.CharField(
        max_length=20,
        choices=BESIN_KALITE_SECENEKLERI,
        default=BESIN_KALITE_INCELEME,
        db_index=True,
        verbose_name="Kalite Durumu",
    )
    source_type = models.CharField(
        max_length=30,
        choices=KAYNAK_TIPI_SECENEKLERI,
        default=KAYNAK_TIPI_MANUAL,
        db_index=True,
        verbose_name="Kaynak Tipi",
    )

    class Meta:
        verbose_name = "Besin"
        verbose_name_plural = "Besinler"
        indexes = [
            models.Index(fields=['isim'], name='posts_besin_isim_idx'),
            models.Index(fields=['barkod'], name='posts_besin_barkod_idx'),
        ]

    def __str__(self):
        return f"{self.isim} ({self.marka})" if self.marka else self.isim


class BesinAlias(models.Model):
    besin = models.ForeignKey(Besin, on_delete=models.CASCADE, related_name='aliases')
    isim = models.CharField(max_length=160, verbose_name="Alternatif Ad")
    normalized = models.CharField(max_length=180, db_index=True, verbose_name="Normalize Ad")
    source = models.CharField(max_length=30, default='auto', db_index=True, verbose_name="Alias Kaynagi")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Olusturulma")

    class Meta:
        verbose_name = "Besin Alias"
        verbose_name_plural = "Besin Aliaslari"
        unique_together = ('besin', 'normalized')
        indexes = [
            models.Index(fields=['normalized'], name='posts_balias_norm_idx'),
        ]

    def save(self, *args, **kwargs):
        from .besin_quality import normalize_food_text

        self.normalized = normalize_food_text(self.isim)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.besin_id} - {self.isim}"

class BesinPorsiyon(models.Model):
    besin = models.ForeignKey(Besin, on_delete=models.CASCADE, related_name='porsiyonlar')
    isim = models.CharField(max_length=50, verbose_name="Porsiyon Birimi (örn: Adet, Kaşık)")
    gram_esdegeri = models.DecimalField(
        max_digits=6, decimal_places=1, 
        verbose_name="Gram Eşdeğeri (1 birim = X gram)"
    )
    varsayilan = models.BooleanField(default=False, db_index=True, verbose_name="Varsayılan Porsiyon")
    sira = models.PositiveSmallIntegerField(default=100, db_index=True, verbose_name="Sıra")

    class Meta:
        verbose_name = "Besin Porsiyonu"
        verbose_name_plural = "Besin Porsiyonları"
        unique_together = ('besin', 'isim')
        ordering = ['sira', 'id']

    def __str__(self):
        return f"{self.besin.isim} - {self.isim} ({self.gram_esdegeri}g)"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.varsayilan:
            BesinPorsiyon.objects.filter(
                besin_id=self.besin_id,
                varsayilan=True,
            ).exclude(pk=self.pk).update(varsayilan=False)
        Besin.objects.filter(pk=self.besin_id).update(updated_at=timezone.now())

    def delete(self, *args, **kwargs):
        besin_id = self.besin_id
        result = super().delete(*args, **kwargs)
        if besin_id:
            Besin.objects.filter(pk=besin_id).update(updated_at=timezone.now())
        return result


class BesinKaynakKaydi(models.Model):
    source_type = models.CharField(max_length=30, choices=KAYNAK_TIPI_SECENEKLERI, db_index=True)
    source_id = models.CharField(max_length=80, db_index=True)
    barkod = models.CharField(max_length=50, blank=True, null=True, db_index=True)
    isim = models.CharField(max_length=180)
    marka = models.CharField(max_length=120, blank=True, default='')
    raw_payload = models.JSONField(default=dict)
    normalized_payload = models.JSONField(default=dict)
    quality_score = models.PositiveSmallIntegerField(default=0, db_index=True)
    quality_status = models.CharField(
        max_length=20,
        choices=BESIN_KALITE_SECENEKLERI,
        default=BESIN_KALITE_INCELEME,
        db_index=True,
    )
    quality_issues = models.JSONField(default=list, blank=True)
    durum = models.CharField(
        max_length=20,
        choices=KAYNAK_KAYDI_DURUM_SECENEKLERI,
        default=KAYNAK_KAYDI_BEKLEMEDE,
        db_index=True,
    )
    besin = models.ForeignKey(Besin, on_delete=models.SET_NULL, null=True, blank=True, related_name='kaynak_kayitlari')
    submitted_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='besin_kaynak_katkilari',
    )
    submitted_from = models.CharField(max_length=20, blank=True, default='', db_index=True)
    reviewed_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='besin_kaynak_incelemeleri',
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Besin Kaynak Kaydi"
        verbose_name_plural = "Besin Kaynak Kayitlari"
        unique_together = ('source_type', 'source_id')
        indexes = [
            models.Index(fields=['source_type', 'durum'], name='posts_bkaynak_src_durum_idx'),
            models.Index(fields=['quality_score'], name='posts_bkaynak_qscore_idx'),
        ]

    def __str__(self):
        return f"{self.source_type}:{self.source_id} - {self.isim}"


class BesinKaliteBayragi(models.Model):
    besin = models.ForeignKey(Besin, on_delete=models.CASCADE, related_name='kalite_bayraklari')
    severity = models.CharField(max_length=12, db_index=True)
    code = models.CharField(max_length=80, db_index=True)
    detail = models.CharField(max_length=255)
    source = models.CharField(max_length=40, blank=True, default='')
    status = models.CharField(
        max_length=12,
        choices=KALITE_BAYRAGI_DURUM_SECENEKLERI,
        default=KALITE_BAYRAGI_AKTIF,
        db_index=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Besin Kalite Bayragi"
        verbose_name_plural = "Besin Kalite Bayraklari"
        unique_together = ('besin', 'code', 'detail')
        indexes = [
            models.Index(fields=['besin', 'status'], name='posts_bflag_besin_status_idx'),
            models.Index(fields=['severity', 'status'], name='posts_bflag_sev_status_idx'),
        ]

    def __str__(self):
        return f"{self.besin_id} {self.severity}:{self.code}"


class BesinAramaLog(models.Model):
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='besin_arama_loglari')
    query = models.CharField(max_length=160)
    normalized_query = models.CharField(max_length=180, db_index=True)
    result_count = models.PositiveSmallIntegerField(default=0)
    top_result = models.ForeignKey(Besin, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    source = models.CharField(max_length=20, default='web', db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "Besin Arama Logu"
        verbose_name_plural = "Besin Arama Loglari"
        indexes = [
            models.Index(fields=['normalized_query', 'created_at'], name='posts_bsearch_norm_date_idx'),
        ]

    def save(self, *args, **kwargs):
        from .besin_quality import normalize_food_text

        self.normalized_query = normalize_food_text(self.query)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.query} ({self.result_count})"


IHTIYAC_DURUM_YENI = 'new'
IHTIYAC_DURUM_ESLESTI = 'linked'
IHTIYAC_DURUM_STAGING = 'staged'
IHTIYAC_DURUM_YOKSAY = 'ignored'

IHTIYAC_DURUM_SECENEKLERI = (
    (IHTIYAC_DURUM_YENI, 'Yeni'),
    (IHTIYAC_DURUM_ESLESTI, 'Eşleştirildi'),
    (IHTIYAC_DURUM_STAGING, "Staging'e Alındı"),
    (IHTIYAC_DURUM_YOKSAY, 'Yok Sayıldı'),
)


class BesinAramaIhtiyaci(models.Model):
    """Sonuçsuz/zayıf besin aramalarını agrege eder.

    ``BesinAramaLog`` tablosundaki ``result_count <= 2`` kayıtlar
    ``normalized_query`` bazında gruplanarak bu tabloya yazılır.
    Admin panelden ``new → linked / staged / ignored`` geçişleri
    yapılarak ihtiyaçlar yönetilir.

    ``linked`` durumunda ``linked_besin`` alanı dolu olmalıdır;
    eşleştirildiğinde ilgili besine otomatik alias eklenir.
    """

    normalized_query = models.CharField(
        max_length=180, unique=True, db_index=True,
        verbose_name="Normalize Sorgu",
    )
    representative_query = models.CharField(
        max_length=160, verbose_name="Temsili Sorgu",
        help_text="En sık aranan ham metin",
    )
    search_count = models.PositiveIntegerField(
        default=1, verbose_name="Arama Sayısı",
    )
    unique_users = models.PositiveIntegerField(
        default=0, verbose_name="Benzersiz Kullanıcı",
    )
    avg_result_count = models.DecimalField(
        max_digits=5, decimal_places=1, default=0,
        verbose_name="Ort. Sonuç Sayısı",
    )
    last_searched_at = models.DateTimeField(verbose_name="Son Arama")
    first_searched_at = models.DateTimeField(verbose_name="İlk Arama")
    durum = models.CharField(
        max_length=10,
        choices=IHTIYAC_DURUM_SECENEKLERI,
        default=IHTIYAC_DURUM_YENI,
        db_index=True,
        verbose_name="Durum",
    )
    linked_besin = models.ForeignKey(
        'Besin', on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='arama_ihtiyaclari',
        verbose_name="Eşleşen Besin",
    )
    linked_kaynak = models.ForeignKey(
        'BesinKaynakKaydi', on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='arama_ihtiyaclari',
        verbose_name="Eşleşen Kaynak Kaydı",
    )
    admin_note = models.TextField(blank=True, default='', verbose_name="Admin Notu")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Oluşturulma")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Güncellenme")

    class Meta:
        verbose_name = "Besin Arama İhtiyacı"
        verbose_name_plural = "Besin Arama İhtiyaçları"
        ordering = ['-search_count']
        indexes = [
            models.Index(
                fields=['durum', '-search_count'],
                name='posts_bihtiyac_durum_cnt_idx',
            ),
            models.Index(
                fields=['-last_searched_at'],
                name='posts_bihtiyac_last_idx',
            ),
        ]

    def __str__(self):
        return f"{self.representative_query} ({self.search_count}×)"

    def clean(self):
        super().clean()
        if self.durum == IHTIYAC_DURUM_ESLESTI and not self.linked_besin_id:
            raise ValidationError({
                'linked_besin': 'Eslestirildi durumunda eslesen besin secilmelidir.'
            })

    def save(self, *args, **kwargs):
        if self.durum == IHTIYAC_DURUM_ESLESTI and not self.linked_besin_id:
            raise ValidationError('Eslestirildi durumunda eslesen besin secilmelidir.')
        if self.durum == IHTIYAC_DURUM_ESLESTI and self.linked_besin:
            from .besin_quality import normalize_food_text
            normalized = normalize_food_text(self.representative_query)
            if normalized:
                BesinAlias.objects.get_or_create(
                    besin=self.linked_besin,
                    normalized=normalized,
                    defaults={'isim': self.representative_query, 'source': 'auto'}
                )
        super().save(*args, **kwargs)


class OgunKaydi(models.Model):
    OGUN_CHOICES = (
        ('sabah', 'Sabah Kahvaltısı'),
        ('ogle', 'Öğle Yemeği'),
        ('aksam', 'Akşam Yemeği'),
        ('atistirmalik', 'Atıştırmalık / Diğer'),
    )

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='ogun_kayitlari')
    tarih = models.DateField(verbose_name="Kayıt Tarihi")
    ogun_tipi = models.CharField(max_length=15, choices=OGUN_CHOICES, verbose_name="Öğün")
    besin = models.ForeignKey(Besin, on_delete=models.SET_NULL, null=True, blank=True, related_name='kayitlar')
    porsiyon = models.ForeignKey(BesinPorsiyon, on_delete=models.SET_NULL, null=True, blank=True, related_name='ogun_kayitlari')
    besin_isim = models.CharField(max_length=150, verbose_name="Besin / Öğün Adı")
    miktar = models.DecimalField(max_digits=6, decimal_places=1, verbose_name="Miktar")
    miktar_birimi = models.CharField(max_length=20, default='g', verbose_name="Birim")
    kalori = models.IntegerField(verbose_name="Toplam Kalori (kcal)")
    protein = models.DecimalField(max_digits=5, decimal_places=1, verbose_name="Toplam Protein (g)")
    karbonhidrat = models.DecimalField(max_digits=5, decimal_places=1, verbose_name="Toplam Karb (g)")
    yag = models.DecimalField(max_digits=5, decimal_places=1, verbose_name="Toplam Yağ (g)")

    class Meta:
        verbose_name = "Öğün Kaydı"
        verbose_name_plural = "Öğün Kayıtları"
        ordering = ['tarih', 'ogun_tipi']
        indexes = [
            models.Index(fields=['user', 'tarih'], name='posts_ogunkaydi_user_tarih_idx'),
            models.Index(fields=['tarih'], name='posts_ogunkaydi_tarih_idx'),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.tarih} - {self.ogun_tipi} - {self.besin_isim}"

class GunlukBeslenmeSu(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='beslenme_su_kayitlari')
    tarih = models.DateField(default=timezone.now)
    su_ml = models.IntegerField(default=0)
    kalori_kcal = models.IntegerField(default=0)
    protein_g = models.DecimalField(max_digits=5, decimal_places=1, default=0.0)
    karbonhidrat_g = models.DecimalField(max_digits=5, decimal_places=1, default=0.0)
    yag_g = models.DecimalField(max_digits=5, decimal_places=1, default=0.0)

    class Meta:
        unique_together = ('user', 'tarih')
        verbose_name_plural = "Günlük Beslenme ve Su Kayıtları"
        db_table = 'posts_gunlukbeslenmesu'

    def __str__(self):
        return f"{self.user.username} - {self.tarih}"

class GuvenlikIhlali(models.Model):
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    ip_adresi = models.GenericIPAddressField()
    yol = models.CharField(max_length=255)
    user_agent = models.TextField()
    tarih = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name_plural = "Güvenlik İhlalleri"
        ordering = ['-tarih']

    def __str__(self):
        return f"{self.user} - {self.ip_adresi} - {self.tarih}"


# Sinyaller: Kullanıcı oluşturulduğunda Profil de oluşturulsun
class AdminActionLog(models.Model):
    ACTION_CHOICES = (
        ('user_ban_toggle', 'User ban toggle'),
        ('user_timeout_set', 'User timeout set'),
        ('user_timeout_clear', 'User timeout clear'),
        ('user_deactivate', 'User deactivate'),
        ('user_reactivate', 'User reactivate'),
        ('content_status', 'Content status change'),
        ('comment_status', 'Comment status change'),
        ('taxonomy_change', 'Taxonomy change'),
        ('security_change', 'Security change'),
        ('export', 'Export'),
        ('food_change', 'Food change'),
        ('hard_delete', 'Hard delete'),
    )

    actor = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='admin_action_logs',
    )
    action = models.CharField(max_length=50, choices=ACTION_CHOICES, db_index=True)
    target_model = models.CharField(max_length=100, blank=True, default='')
    target_id = models.CharField(max_length=64, blank=True, default='')
    target_label = models.CharField(max_length=255, blank=True, default='')
    metadata = models.JSONField(blank=True, default=dict)
    ip_adresi = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True, default='')
    tarih = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-tarih']
        verbose_name = 'Admin action log'
        verbose_name_plural = 'Admin action logs'
        permissions = (
            ('access_yonetim_v2', 'Can access Yonetim V2'),
            ('manage_yonetim_users', 'Can manage users in Yonetim V2'),
            ('moderate_yonetim_content', 'Can moderate content in Yonetim V2'),
            ('manage_yonetim_taxonomy', 'Can manage categories and badges in Yonetim V2'),
            ('manage_yonetim_security', 'Can manage security in Yonetim V2'),
            ('export_yonetim_data', 'Can export data in Yonetim V2'),
            ('manage_yonetim_foods', 'Can manage foods in Yonetim V2'),
            ('hard_delete_yonetim_records', 'Can hard delete records in Yonetim V2'),
        )
        indexes = [
            models.Index(fields=['actor', 'tarih'], name='posts_adminlog_actor_tarih_idx'),
            models.Index(fields=['target_model', 'target_id'], name='posts_adminlog_target_idx'),
        ]

    def __str__(self):
        return f"{self.actor} - {self.action} - {self.tarih}"


from django.db.models import Sum
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

def gunluk_toplami_guncelle(user, tarih):
    kayitlar = OgunKaydi.objects.filter(user=user, tarih=tarih)
    toplamlar = kayitlar.aggregate(
        toplam_kalori=Sum('kalori'),
        toplam_protein=Sum('protein'),
        toplam_karbonhidrat=Sum('karbonhidrat'),
        toplam_yag=Sum('yag'),
    )

    gunluk_ozet, created = GunlukBeslenmeSu.objects.get_or_create(
        user=user,
        tarih=tarih,
        defaults={
            'su_ml': 0,
            'kalori_kcal': 0,
            'protein_g': Decimal('0.0'),
            'karbonhidrat_g': Decimal('0.0'),
            'yag_g': Decimal('0.0'),
        },
    )

    gunluk_ozet.kalori_kcal = toplamlar['toplam_kalori'] or 0
    gunluk_ozet.protein_g = Decimal(str(toplamlar['toplam_protein'] or '0.0'))
    gunluk_ozet.karbonhidrat_g = Decimal(str(toplamlar['toplam_karbonhidrat'] or '0.0'))
    gunluk_ozet.yag_g = Decimal(str(toplamlar['toplam_yag'] or '0.0'))
    gunluk_ozet.save()

@receiver(pre_save, sender=OgunKaydi)
def ogun_kaydi_onceki_toplam_anahtari(sender, instance, **kwargs):
    if not instance.pk:
        instance._onceki_toplam_anahtari = None
        return

    onceki = OgunKaydi.objects.filter(pk=instance.pk).values('user_id', 'tarih').first()
    instance._onceki_toplam_anahtari = (
        (onceki['user_id'], onceki['tarih'])
        if onceki and (onceki['user_id'] != instance.user_id or onceki['tarih'] != instance.tarih)
        else None
    )

@receiver(post_save, sender=OgunKaydi)
def ogun_kaydi_kaydedildi(sender, instance, **kwargs):
    onceki = getattr(instance, '_onceki_toplam_anahtari', None)
    if onceki:
        user_id, tarih = onceki
        gunluk_toplami_guncelle(User.objects.get(pk=user_id), tarih)
    gunluk_toplami_guncelle(instance.user, instance.tarih)

@receiver(post_delete, sender=OgunKaydi)
def ogun_kaydi_silindi(sender, instance, **kwargs):
    gunluk_toplami_guncelle(instance.user, instance.tarih)

@receiver(post_save, sender=User)
def create_user_profile(sender, instance, created, **kwargs):
    if created:
        Profil.objects.create(user=instance)

# --- AKTİVİTE SİNYALLERİ ---
@receiver(post_save, sender=Icerik)
def aktivite_create_post(sender, instance, created, **kwargs):
    if created:
        Aktivite.objects.create(
            user=instance.yazar,
            tur='icerik',
            icerik=instance,
            detay="Yeni gönderi oluşturdun"
        )
        check_rozet_aktiviteleri(instance.yazar)

@receiver(post_save, sender=Yorum)
def aktivite_create_comment(sender, instance, created, **kwargs):
    if created:
        try:
            Aktivite.objects.create(
                user=instance.yazar,
                tur='yorum',
                icerik=instance.icerik,
                yorum=instance,
                detay="Yorum yaptın"
            )
            check_rozet_aktiviteleri(instance.yazar)
        except Exception:
            logger.exception(
                "Yorum aktivitesi yazilamadi (user=%s, yorum=%s)",
                instance.yazar_id, instance.pk,
            )

from django.db.models.signals import m2m_changed


def _m2m_ciftleri(instance, pk_set, reverse, HedefModel):
    """m2m sinyalini (kullanici, hedef) ciftlerine cevirir.

    Django m2m_changed'i iliskinin iki yonunden de tetikler:
      duz  (reverse=False): instance = hedef (Icerik/Yorum), pk_set = User pk'leri
      ters (reverse=True):  instance = User,                 pk_set = hedef pk'leri

    Handler'lar eskiden yalnizca duz yonu varsayiyordu. Ters yonde
    User.objects.filter(pk__in=<hedef pk'leri>) pk'si tesadufen esleseen
    BASKA bir kullaniciyi getiriyor, ardindan hedef FK'sina User atanmaya
    calisiliyordu. Ciplak 'except:' bunu yuttugu icin sonuc sessiz veri
    kaybiydi: user.kaydedilen_icerikler.add(...) ile kaydedilen icerik
    profil aktivite akisinda hic gorunmuyordu.

    Kullanicilar/hedefler TEK sorguda cekilir; eskiden dongu icinde
    User.objects.get(pk=...) vardi ve toplu islemde N+1 uretiyordu.
    """
    if not pk_set:
        return []
    if reverse:
        return [(instance, hedef) for hedef in HedefModel.objects.filter(pk__in=pk_set)]
    return [(user, instance) for user in User.objects.filter(pk__in=pk_set)]


def _m2m_id_ciftleri(instance, pk_set, reverse):
    """Silme yolu icin (user_id, hedef_id) ciftleri.

    Aktivite silmek yalnizca id'lere ihtiyac duyar; nesneleri cekmeye gerek yok.
    """
    if not pk_set:
        return []
    if reverse:
        return [(instance.pk, hedef_id) for hedef_id in pk_set]
    return [(user_id, instance.pk) for user_id in pk_set]


@receiver(m2m_changed, sender=Yorum.begenenler.through)
def aktivite_like_comment(sender, instance, action, pk_set, reverse=False, **kwargs):
    if action == "post_add":
        for user, yorum in _m2m_ciftleri(instance, pk_set, reverse, Yorum):
            try:
                # Kendi kendine beğeni yapınca aktivite oluşmasın (opsiyonel)
                # if user != yorum.yazar:
                Aktivite.objects.create(
                    user=user,
                    tur='begeni',
                    icerik=yorum.icerik,
                    yorum=yorum,
                    detay="Bir yorumu beğendin"
                )
                check_rozet_aktiviteleri(user)
            except Exception:
                # Aktivite/rozet yan etkisi begeninin kendisini bozmamali,
                # ama sessizce yutulmamali da — ciplak 'except:' KeyboardInterrupt
                # ve SystemExit'i de yakaliyordu.
                logger.exception(
                    "Yorum begeni aktivitesi yazilamadi (user=%s, yorum=%s)",
                    user.pk, yorum.pk,
                )
    elif action == "post_remove":
        # Begeni geri alindiginda ilgili Aktivite'yi de kaldir (API paritesi).
        # Yorum FK'si yeterince ayirt edici; tur+yorum ile hedefliyoruz.
        for user_id, yorum_id in _m2m_id_ciftleri(instance, pk_set, reverse):
            try:
                Aktivite.objects.filter(
                    user_id=user_id, tur='begeni', yorum_id=yorum_id,
                ).delete()
            except Exception:
                logger.exception(
                    "Yorum begeni aktivitesi silinemedi (user=%s, yorum=%s)",
                    user_id, yorum_id,
                )

@receiver(m2m_changed, sender=Icerik.kaydedenler.through)
def aktivite_save_post(sender, instance, action, pk_set, reverse=False, **kwargs):
    if action == "post_add":
        for user, icerik in _m2m_ciftleri(instance, pk_set, reverse, Icerik):
            try:
                Aktivite.objects.create(
                    user=user,
                    tur='kayit',
                    icerik=icerik,
                    detay="İçeriği kaydettin"
                )
            except Exception:
                logger.exception(
                    "Kayit aktivitesi yazilamadi (user=%s, icerik=%s)",
                    user.pk, icerik.pk,
                )
    elif action == "post_remove":
        # Kayit geri alindiginda 'kayit' Aktivite'sini kaldir (API paritesi).
        for user_id, icerik_id in _m2m_id_ciftleri(instance, pk_set, reverse):
            try:
                Aktivite.objects.filter(
                    user_id=user_id, tur='kayit', icerik_id=icerik_id,
                ).delete()
            except Exception:
                logger.exception(
                    "Kayit aktivitesi silinemedi (user=%s, icerik=%s)",
                    user_id, icerik_id,
                )

@receiver(m2m_changed, sender=Icerik.begenenler.through)
def aktivite_like_post(sender, instance, action, pk_set, reverse=False, **kwargs):
    if action == "post_add":
        for user, icerik in _m2m_ciftleri(instance, pk_set, reverse, Icerik):
            try:
                Aktivite.objects.create(
                    user=user,
                    tur='begeni',
                    icerik=icerik,
                    detay="Icerigi begendin"
                )
                check_rozet_aktiviteleri(user)
            except Exception:
                logger.exception(
                    "Icerik begeni aktivitesi yazilamadi (user=%s, icerik=%s)",
                    user.pk, icerik.pk,
                )
    elif action == "post_remove":
        # Begeni geri alindiginda icerik-begeni Aktivite'sini kaldir.
        # yorum__isnull=True: ayni makaledeki yorum-begeni kayitlarina dokunma.
        for user_id, icerik_id in _m2m_id_ciftleri(instance, pk_set, reverse):
            try:
                Aktivite.objects.filter(
                    user_id=user_id, tur='begeni',
                    icerik_id=icerik_id, yorum__isnull=True,
                ).delete()
            except Exception:
                logger.exception(
                    "Icerik begeni aktivitesi silinemedi (user=%s, icerik=%s)",
                    user_id, icerik_id,
                )

# --- ROZET HEDEFLERİ ---
# TEK KAYNAK: posts_rozet tablosu (Rozet modeli). Aşağıdaki sabitler yalnızca
# tablo boş/erişilemez olduğunda devreye giren güvenli varsayılanlardır.
# fitrehber-api aynı tabloyu okur; eşikler adminden değiştirilince web + mobil
# birlikte güncellenir. Yerleşik 6 rozet seed migration'ı ile DB'ye yazılır.
ROZET_HEDEFLERI = {
    'ilk_adim': {'soru': 1},
    'aktif': {'soru': 10, 'yorum': 15, 'begeni': 20},
    'begenme': {'begeni': 200},
    'populer': {'soru': 100},
    'konuskan': {'yorum': 150},
    'vip': {'soru': 300, 'yorum': 450, 'begeni': 600},
}
BUILTIN_ROZET_KEYS = tuple(ROZET_HEDEFLERI)

ROZET_AKTIVITE_DETAY = {
    'ilk_adim': 'İlk Adım rozetini kazandın',
    'aktif': 'Aktif rozetini kazandın',
    'begenme': 'Beğenme rozetini kazandın',
    'populer': 'Popüler rozetini kazandın',
    'konuskan': 'Konuşkan rozetini kazandın',
    'vip': 'VIP rozetini kazandın',
}


def rozet_hedefleri():
    """Yerleşik rozet eşiklerini DB'den okur; kayıt yoksa sabitlere düşer.

    fitrehber-api'deki rozet_hedefleri() ile birebir aynı davranır — iki
    platformun eşikleri posts_rozet üzerinden tek kaynaktan yönetilir.
    """
    cached = cache.get(ROZET_HEDEFLERI_CACHE_KEY)
    if cached is not None:
        return cached

    hedefler = {key: dict(degerler) for key, degerler in ROZET_HEDEFLERI.items()}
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
        cache.set(ROZET_HEDEFLERI_CACHE_KEY, hedefler, timeout=ROZET_CACHE_TIMEOUT)
    except Exception:
        # Tablo henüz oluşmadıysa (migration öncesi) sabitlerle devam et.
        pass
    return hedefler


def ozel_rozet_listesi():
    """Admin panelinden eklenen özel rozetleri döner (cache destekli)."""
    cached = cache.get(OZEL_ROZETLER_CACHE_KEY)
    if cached is not None:
        return cached

    rozetler = []
    try:
        rozetler = list(Rozet.objects.filter(aktif=True).exclude(key__in=BUILTIN_ROZET_KEYS))
        cache.set(OZEL_ROZETLER_CACHE_KEY, rozetler, timeout=ROZET_CACHE_TIMEOUT)
    except Exception:
        pass
    return rozetler


def rozet_kosul_sagliyor(hedef, toplam_soru, toplam_yorum, yapilan_begeni):
    """hedef dict'indeki tanımlı TÜM eşikler karşılanıyorsa True döner."""
    if not hedef:
        return False
    if hedef.get('soru') and toplam_soru < hedef['soru']:
        return False
    if hedef.get('yorum') and toplam_yorum < hedef['yorum']:
        return False
    if hedef.get('begeni') and yapilan_begeni < hedef['begeni']:
        return False
    return True


def check_rozet_aktiviteleri(user):
    toplam_soru = Icerik.published.filter(yazar=user, tur='soru').count()
    toplam_yorum = Yorum.published.filter(yazar=user).count()
    yapilan_begeni = (
        user.begendigi_yorumlar.filter(
            durum=YAYIN_DURUMU_YAYINDA,
            icerik__durum=YAYIN_DURUMU_YAYINDA,
        ).count()
        + user.begendigi_icerikler.filter(durum=YAYIN_DURUMU_YAYINDA).count()
    )

    h = rozet_hedefleri()
    rozetler = []
    for key in BUILTIN_ROZET_KEYS:
        if rozet_kosul_sagliyor(h.get(key), toplam_soru, toplam_yorum, yapilan_begeni):
            rozetler.append(ROZET_AKTIVITE_DETAY[key])

    # Admin panelinden eklenen özel rozetler (fitrehber-api ile parite):
    # tanımlı tüm hedefleri karşılanan özel rozet için de Aktivite üretilir.
    try:
        for rozet in ozel_rozet_listesi():
            hedef = {}
            if rozet.hedef_soru > 0:
                hedef['soru'] = rozet.hedef_soru
            if rozet.hedef_yorum > 0:
                hedef['yorum'] = rozet.hedef_yorum
            if rozet.hedef_begeni > 0:
                hedef['begeni'] = rozet.hedef_begeni
            if rozet_kosul_sagliyor(hedef, toplam_soru, toplam_yorum, yapilan_begeni):
                rozetler.append(f"{rozet.isim} rozetini kazandın")
    except Exception:
        pass

    if not rozetler:
        return

    mevcut_rozetler = set(
        Aktivite.objects.filter(
            user=user,
            tur='rozet',
            detay__in=rozetler,
        ).values_list('detay', flat=True)
    )

    yeni_aktiviteler = [
        Aktivite(user=user, tur='rozet', detay=detay)
        for detay in rozetler
        if detay not in mevcut_rozetler
    ]
    if yeni_aktiviteler:
        Aktivite.objects.bulk_create(yeni_aktiviteler)
