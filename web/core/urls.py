from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path
from django.views.generic.base import RedirectView

from core.forms import CustomPasswordResetForm
from core.views import (
    CustomPasswordResetConfirmView,
    CustomPasswordResetView,
    InstantConfirmEmailView,
)
from posts.views import (
    anasayfa, forum_sayfasi, detay, detay_eski_yonlendir, kayit_ol, giris_yap, cikis_yap, onboarding,
    icerik_ekle, icerik_sil, icerik_duzenle, profil_sayfasi, profil_duzenle,
    profil_icerikleri, yorum_begen, icerik_kaydet, icerik_begen, yorum_sil, arama, kurallar, yasal_sayfa,
    kalori_hesaplama, kalori_hesapla,
    ckeditor_resim_yukle, dogrulama_mail_gonder,
    profil_foto_guncelle, profil_foto_sil, robots_txt, sitemap_xml, google_site_verification,
    mobile_google_start, mobile_auth_callback,
)
from posts.api import aktivite_kaydet, canli_arama
from posts.beslenme_views import (
    beslenme, beslenme_gun, besin_ara, besin_katki, ogun_ekle, ogun_guncelle, ogun_sil,
    ogunleri_kopyala, su_ekle,
)
from core.api_mobile_auth import mobile_register, mobile_resend_verification, mobile_password_reset_request
from django.conf import settings
from django.conf.urls.static import static

urlpatterns = [
    # Admin İşlemleri (Önce Tanımla)
    path('yonetim/kullanici/<int:user_id>/', RedirectView.as_view(url='/yonetim/kullanicilar/%(user_id)d/', permanent=True)),
    path('yonetim/guvenlik-kayitlari/', RedirectView.as_view(url='/yonetim/guvenlik/', permanent=True)),
    path('yonetim/indir/', RedirectView.as_view(url='/yonetim/export/', permanent=True)),
    path('yonetim/', include('posts.yonetim.urls')),
    path('ckeditor-yukle/', ckeditor_resim_yukle, name='ckeditor_resim_yukle'),

    # Şifre Sıfırlama ve Giriş İşlemleri İçin
    path('hesap/password_reset/', 
         CustomPasswordResetView.as_view(
             form_class=CustomPasswordResetForm,
             success_url='/hesap/password_reset/done/'
         ), 
         name='password_reset'),
    path(
        'hesap/reset/<uidb64>/<token>/',
        CustomPasswordResetConfirmView.as_view(
            template_name='registration/password_reset_confirm.html'
        ),
        name='password_reset_confirm',
    ),
    path('hesap/reset/done/', 
         auth_views.PasswordResetCompleteView.as_view(
             template_name='registration/password_reset_complete.html'
         ), 
         name='password_reset_complete'),
    path('hesap/', include('django.contrib.auth.urls')),
    path('accounts/confirm-email/<str:key>/', InstantConfirmEmailView.as_view(), name='email_confirm_magic'),
    path('accounts/mobile-google/start/', mobile_google_start, name='mobile_google_start'),
    path('accounts/mobile-token/', mobile_auth_callback, name='mobile_auth_callback'),

    # Mobil JSON Auth Endpoints
    path('mobile/auth/register/', mobile_register, name='mobile_register'),
    path('mobile/auth/verification/resend/', mobile_resend_verification, name='mobile_resend_verification'),
    path('mobile/auth/password-reset/request/', mobile_password_reset_request, name='mobile_password_reset_request'),

    path('accounts/', include('allauth.urls')),

    path('', anasayfa, name='anasayfa'),
    path('google4c81f11de67ce22.html', google_site_verification, name='google_site_verification'),
    path('robots.txt', robots_txt, name='robots_txt'),
    path('sitemap.xml', sitemap_xml, name='sitemap_xml'),
    path('forum/', forum_sayfasi, name='forum'),
    # SEO dostu slug URL'ler (kanonik adresler)
    path('makale/<slug:slug>/', detay, name='makale_detay'),
    path('soru/<slug:slug>/', detay, name='soru_detay'),
    # Eski ID tabanli adresler kalici olarak slug URL'ye yonlenir
    path('detay/<int:id>/', detay_eski_yonlendir, name='detay'),
    path('kayit/', kayit_ol, name='kayit'),
    path('giris/', giris_yap, name='giris'),
    path('cikis/', cikis_yap, name='cikis'),
    path('onboarding/', onboarding, name='onboarding'),
    path('ekle/', icerik_ekle, name='ekle'),
    path('sil/<int:id>/', icerik_sil, name='sil'),
    path('duzenle/<int:id>/', icerik_duzenle, name='icerik_duzenle'),
    path('profil/<str:username>/icerikler/', profil_icerikleri, name='profil_icerikleri'),
    path('profil/<str:username>/', profil_sayfasi, name='profil'),
    path('aktivite-kaydet/', aktivite_kaydet, name='aktivite_kaydet'),
    path('canli-arama/', include([
        path('', canli_arama, name='canli_arama'),
    ])),
    path('dogrulama-gonder/', dogrulama_mail_gonder, name='dogrulama_mail_gonder'),
    path('profil-duzenle/', profil_duzenle, name='profil_duzenle'),
    path('profil-foto/guncelle/', profil_foto_guncelle, name='profil_foto_guncelle'),
    path('profil-foto/sil/', profil_foto_sil, name='profil_foto_sil'),
    path('begen/<int:id>/', yorum_begen, name='yorum_begen'),
    path('icerik-begen/<int:id>/', icerik_begen, name='icerik_begen'),
    path('kaydet/<int:id>/', icerik_kaydet, name='icerik_kaydet'),
    path('yorum-sil/<int:id>/', yorum_sil, name='yorum_sil'),
    path('arama/', arama, name='arama'),
    path('kurallar/', kurallar, name='kurallar'),

    # Kalori Hesaplama araci (anonim, SEO odakli)
    path('kalori-hesaplama/', kalori_hesaplama, name='kalori_hesaplama'),
    path('kalori-hesaplama/hesapla/', kalori_hesapla, name='kalori_hesapla'),

    # Beslenme Takibi (giris gerektirir)
    path('beslenme/', beslenme, name='beslenme'),
    path('beslenme/gun/', beslenme_gun, name='beslenme_gun'),
    path('beslenme/besin-ara/', besin_ara, name='besin_ara'),
    path('beslenme/besin-katki/', besin_katki, name='besin_katki'),
    path('beslenme/ogun-ekle/', ogun_ekle, name='ogun_ekle'),
    path('beslenme/ogunleri-kopyala/', ogunleri_kopyala, name='ogunleri_kopyala'),
    path('beslenme/ogun/<int:pk>/guncelle/', ogun_guncelle, name='ogun_guncelle'),
    path('beslenme/ogun/<int:pk>/sil/', ogun_sil, name='ogun_sil'),
    path('beslenme/su-ekle/', su_ekle, name='su_ekle'),

    # Yasal / kurumsal sayfalar (AdSense ve KVKK uyumu icin zorunlu)
    path('hakkimizda/', yasal_sayfa, {'sayfa': 'hakkimizda'}, name='hakkimizda'),
    path('iletisim/', yasal_sayfa, {'sayfa': 'iletisim'}, name='iletisim'),
    path('gizlilik-politikasi/', yasal_sayfa, {'sayfa': 'gizlilik_politikasi'}, name='gizlilik_politikasi'),
    path('kvkk-aydinlatma-metni/', yasal_sayfa, {'sayfa': 'kvkk'}, name='kvkk'),
    path('cerez-politikasi/', yasal_sayfa, {'sayfa': 'cerez_politikasi'}, name='cerez_politikasi'),
    path('kullanim-sartlari/', yasal_sayfa, {'sayfa': 'kullanim_sartlari'}, name='kullanim_sartlari'),
    path('veri-kaynaklari/', yasal_sayfa, {'sayfa': 'veri_kaynaklari'}, name='veri_kaynaklari'),

    path('admin/', admin.site.urls),
    path("favicon.ico", RedirectView.as_view(url=settings.STATIC_URL + "images/favicons/favicon.ico?v=20260311c", permanent=False)),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
