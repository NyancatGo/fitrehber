from django.urls import path, include

# NOT: `django.contrib.admin` bilinçli olarak mount edilmiyor.
# API saf bir JSON/REST servisi; yönetim işlemleri WEB'in /yonetim/ panelinde
# yapılır. Admin'in API hostunda açık olması, WEB ile paylaşılan `auth_user`
# tablosuna (superuser/parola) erişim açarken aynı zamanda rate-limit
# koruması olmayan bir giriş ekranı anlamına gelirdi.
urlpatterns = [
    path('api/', include('api.urls')),
]
