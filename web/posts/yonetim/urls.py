from django.urls import path

from . import views


app_name = 'yonetim'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('kullanicilar/', views.users, name='users'),
    path('kullanicilar/<int:user_id>/', views.user_detail, name='user_detail'),
    path('kullanicilar/<int:user_id>/ban/', views.user_ban_toggle, name='user_ban_toggle'),
    path('kullanicilar/<int:user_id>/timeout/', views.user_timeout, name='user_timeout'),
    path('kullanicilar/<int:user_id>/aktiflik/', views.user_active_toggle, name='user_active_toggle'),
    path('kullanicilar/<int:user_id>/sil/', views.user_delete, name='user_delete'),
    path('icerikler/', views.contents, name='contents'),
    path('icerikler/<int:content_id>/durum/', views.content_status, name='content_status'),
    path('yorumlar/', views.comments, name='comments'),
    path('yorumlar/<int:comment_id>/durum/', views.comment_status, name='comment_status'),
    path('siniflandirma/', views.taxonomy, name='taxonomy'),
    path('siniflandirma/kategori/<int:category_id>/', views.category_edit, name='category_edit'),
    path('siniflandirma/kategori/<int:category_id>/sil/', views.category_delete, name='category_delete'),
    path('siniflandirma/rozet/<int:badge_id>/', views.badge_edit, name='badge_edit'),
    path('siniflandirma/rozet/<int:badge_id>/sil/', views.badge_delete, name='badge_delete'),
    path('guvenlik/', views.security, name='security'),
    path('guvenlik/ip-ban/<int:ip_id>/sil/', views.ip_ban_delete, name='ip_ban_delete'),
    path('export/', views.export, name='export'),
    path('besinler/', views.foods, name='foods'),
    path('besinler/<int:food_id>/', views.food_edit, name='food_edit'),
]
