from django.urls import path

from . import views
from . import auth_views
from .ai_views import AiChatView, AiFeedbackView

urlpatterns = [
    # Health — deploy dogrulamasi ve uptime izleme. Herkese acik, veri
    # dondurmez, throttle uygulanmaz.
    path('health/', views.SaglikEndpoints.as_view()),
    # Auth
    path('auth/register/', auth_views.register),
    path('auth/login/', auth_views.login),
    path('auth/google/token/', auth_views.google_token_exchange),
    # Access token suresi dolunca mobil uygulama refresh token ile yeni
    # access token alir (SimpleJWT; ROTATE_REFRESH_TOKENS=True → yeni refresh
    # token da doner). Throttle'lu surum kullanilir (auth_refresh kapsami).
    path('auth/token/refresh/', auth_views.TokenRefreshThrottleView.as_view()),
    # AI Asistan
    path('ai/chat/', AiChatView.as_view()),
    path('ai/feedback/', AiFeedbackView.as_view()),
    # İçerik
    path('kategoriler/', views.KategoriListesi.as_view()),
    path('icerikler/', views.IcerikListesi.as_view()),
    path('icerikler/<int:pk>/', views.IcerikDetay.as_view()),
    path('icerikler/<int:icerik_id>/begen/', views.IcerikBegen.as_view()),
    path('icerikler/<int:icerik_id>/kaydet/', views.IcerikKaydet.as_view()),
    path('icerikler/<int:icerik_id>/yorumlar/', views.YorumListesi.as_view()),
    path('yorumlar/<int:pk>/', views.YorumDetay.as_view()),
    path('yorumlar/<int:yorum_id>/begen/', views.YorumBegen.as_view()),
    # Yorum Yanıtları (Lazy Loading)
    path('yorumlar/<int:yorum_id>/yanitlar/', views.YorumYanitlari.as_view()),
    # Beslenme
    path('besinler/sync/', views.BesinSync.as_view()),
    path('besinler/arama-log/', views.BesinAramaLogCreate.as_view()),
    path('besinler/katki/', views.BesinKatkiCreate.as_view()),
    path('besinler/barkod-sorgula/', views.BesinBarkodSorgula.as_view()),
    path('besinler/', views.BesinArama.as_view()),
    path('beslenme/ekle/', views.OgunEkle.as_view()),
    path('beslenme/kopyala/', views.OgunKopyala.as_view()),
    path('beslenme/son-besinler/', views.SonKullanilanBesinler.as_view()),
    path('beslenme/guncelle/<int:pk>/', views.OgunGuncelle.as_view()),
    path('beslenme/sil/<int:pk>/', views.OgunSil.as_view()),
    # Profil
    path('profil/onboard/', views.ProfilOnboard.as_view()),
    path('profil/beslenme-su/', views.BeslenmeSuDetay.as_view()),
    # Oturum acan kullanicinin kendi profili (id URL'de degil, JWT'den).
    path('profil/', views.ProfilBenim.as_view()),
    path('profil/<int:user_id>/', views.ProfilDetay.as_view()),
    path('profil/<int:user_id>/icerikler/', views.ProfilIcerikleri.as_view()),
    path('profil/<int:user_id>/kaydedilenler/', views.ProfilKaydedilenler.as_view()),
    path('profil/<int:user_id>/begeniler/', views.ProfilBegeniler.as_view()),
]
