from django import template
from django.template.defaultfilters import timesince as django_timesince
from django.utils import timezone
from datetime import datetime

from posts.html_sanitizer import sanitize_article_html
from posts.image_optimization import add_local_image_dimensions, mark_local_image_loading_attributes
from django.utils.safestring import mark_safe

register = template.Library()


def _icerik_guvenilir_mi(icerik) -> bool:
    """Bu içerik güvenilir mi? (superuser'a ait mi?)

    Güvenilir içerikte iki özellik korunur:

    * ``<style>`` blokları — yazarın makale için yazdığı özel CSS.
    * ``id`` öznitelikleri — sayfa içi bağlantılar (İçindekiler kutusu:
      ``href="#ozet"`` + ``<h2 id="ozet">``).

    Neden sadece superuser?
    -------------------
    Düzenli kullanıcı "soru" içeriğinde CSS ile sahte bir giriş formu
    overlay'i yapabilirdi — yöneticinin şifresini çalma (CSS/phishing) veya
    sayfayı bozma. ``id`` ise DOM clobbering için risklidir: sayfanın JS'i
    ``window.<ad>`` ile erişirse saldırganın ``<div id="search">`` elemanı o
    özelliği gizleyebilir.

    'haber' (makale) içerikleri yalnızca superuser tarafından oluşturulabildiği
    için (posts/views.py → icerik_ekle) tür kontrolü de güvenilir bir
    sinyaldir.
    """
    if icerik is None:
        return False
    if getattr(icerik, 'tur', None) == 'haber':
        return True
    yazar = getattr(icerik, 'yazar', None)
    return bool(getattr(yazar, 'is_superuser', False))


# Eski adiyla uyumluluk (diger modullerden cagrilabilir).
_style_izni_var = _icerik_guvenilir_mi


@register.filter(name="local_image_attrs")
def local_image_attrs(value, icerik=None):
    # XSS korumasi (render zamani): icerik mark_safe ile HAM olarak
    # render edildigi icin, DB'de daha once kaydedilmis zararli HTML de
    # temizlenmeli. Kaydetme sirasinda da temizleniyor, ama veritabaninda
    # eskiden kaydedilmis icerik icin bu ikinci katman sart.
    # Maliyet olculdu: 19.5 KB makale icin ~5 ms (mevcut filtreyle ayni).
    #
    # NOT: `icerik` guvenilir ise yazarin ozel CSS'i (<style> bloklari) ve
    # sayfa ici baglantilari (id) korunur.
    guvenilir = _icerik_guvenilir_mi(icerik)
    safe_value = sanitize_article_html(
        value or "", allow_style=guvenilir, allow_ids=guvenilir
    )
    # Önce width/height ekle (CLS icin), sonra loading/decoding ekle
    with_dims = add_local_image_dimensions(safe_value)
    return mark_local_image_loading_attributes(with_dims)


@register.filter(name="icerik_kendi_basligi_var_mi")
def icerik_kendi_basligi_var_mi(icerik) -> bool:
    """İçeriğin gövdesinde kendi `<h1>` başlığı var mı?

    Neden gerekli?
    --------------
    Yazar makalesi bir web sayfasının kopyası olarak kaydediliyor. O sayfanın
    kendi `<h1>`'i (hero başlığı) geliyor ve platformun başlık satırıyla
    ÜST ÜSTE biniyor — üstelik farklı metinler oluyor:

        platform : "Whey Protein: Performansa Katkısı ve Sağlık Üzerindeki Etkileri"
        içerik   : "Whey Protein: Faydaları, Etkileri ve Olası Riskleri"

    Okuyucu hangisinin makalenin başlığı olduğunu anlayamıyor.

    Bu yüzden: içerik kendi `<h1>`'ini taşıyorsa platformun başlık satırı
    gizlenir ve makalenin kendi başlığı tek başlık olur. Platformun kanonik
    başlığı yine de `<title>`, `og:title`, liste sayfaları, arama ve API'de
    yerini korur.
    """
    yazi = getattr(icerik, 'yazi', '') or ''
    return '<h1' in yazi.lower()


@register.filter(name="avatar_url")
def avatar_url(user):
    if not user:
        return ""

    try:
        profil = user.profil
        photo = profil.foto
    except Exception:
        return ""

    if not photo:
        return ""

    try:
        if photo.name and photo.storage.exists(photo.name):
            return photo.url
    except Exception:
        return ""

    return ""


@register.filter(name="safe_timesince")
def safe_timesince(value):
    """
    timesince filter'ı timezone-aware datetime bekler.
    Eğer datetime naive ise, timezone-aware hale getirir.
    """
    if value is None:
        return ""
    try:
        # Eğer zaten timezone-aware ise direkt kullan
        if timezone.is_aware(value):
            return django_timesince(value)
        # Naive datetime ise Europe/Istanbul timezone'u ekle
        else:
            local_tz = timezone.get_current_timezone()
            aware_value = timezone.make_aware(value, local_tz)
            return django_timesince(aware_value)
    except Exception:
        return ""


@register.filter(name="safe_image_width")
def safe_image_width(image_field, default=""):
    """
    Resim dosyası disk üzerinde yoksa FileNotFoundError yerine default döner.
    """
    try:
        if image_field and image_field.name:
            return image_field.width
    except (FileNotFoundError, OSError, Exception):
        pass
    return default


@register.filter(name="safe_image_height")
def safe_image_height(image_field, default=""):
    """
    Resim dosyası disk üzerinde yoksa FileNotFoundError yerine default döner.
    """
    try:
        if image_field and image_field.name:
            return image_field.height
    except (FileNotFoundError, OSError, Exception):
        pass
    return default
