from pathlib import Path
import re
import secrets
from urllib.parse import urlencode, urlsplit
from xml.sax.saxutils import escape as xml_escape

from django.conf import settings
from django.shortcuts import render, get_object_or_404, redirect, reverse
from django.db.models import Q, Count, Sum, Prefetch, Max
from django.core.cache import cache
from django.core.exceptions import ValidationError

# --- ANA SAYFA ---
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from .models import (
    BUILTIN_ROZET_KEYS,
    Icerik,
    Kategori,
    MobileOAuthCode,
    Profil,
    Rozet,
    YAYIN_DURUMU_YAYINDA,
    Yorum,
    rozet_hedefleri,
)
from .forms import (
    PROFILE_IMAGE_EXTENSIONS,
    IcerikFormu,
    KullaniciGuncellemeFormu,
    KullaniciKayitFormu,
    OnboardingForm,
    ProfilFormu,
    YorumFormu,
    normalize_email,
    validate_image_upload,
)
from django.contrib.auth.models import User
from django.contrib.auth import login, logout
from allauth.account.models import EmailAddress
from django.contrib.auth.forms import AuthenticationForm
from django.contrib import messages
from django.http import JsonResponse, HttpResponse, HttpResponseRedirect, HttpResponsePermanentRedirect, StreamingHttpResponse, Http404
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from django.template.loader import render_to_string
from django.utils import timezone
from datetime import timedelta
from .decorators import check_ban, check_timeout
from .image_optimization import close_file_field, delete_media_file, optimize_profile_photo, optimize_uploaded_image
from .seo import (
    absolute_url,
    blog_posting_json_ld,
    breadcrumb_json_ld,
    clean_text,
    content_description,
    content_image_url,
    discussion_posting_json_ld,
    faq_page_json_ld,
)
from . import kalori_hesaplayici
from django.views.decorators.http import require_POST
from core.security_utils import get_client_ip
from core.signup_limits import increment_signup_count, is_signup_limited

PROFILE_CONTENT_PAGE_SIZE = 3
PROFILE_CONTENT_TYPES = {'paylasim', 'kaydedilen', 'begeni'}
MOBILE_OAUTH_STATE_RE = re.compile(r'^[A-Za-z0-9_-]{32,128}$')
MOBILE_OAUTH_CHALLENGE_RE = re.compile(r'^[A-Za-z0-9_-]{43}$')
MOBILE_OAUTH_CODE_TTL = timedelta(minutes=5)

# Native mobil uygulamanin deep link adresi. redirect_uri verilmezse
# (eski uygulama surumleri) bu varsayilan kullanilir.
MOBILE_OAUTH_NATIVE_REDIRECT = 'fitrehber://oauth/callback'


def _published_count_annotations():
    return {
        'yorum_sayisi': Count(
            'yorumlar',
            filter=Q(yorumlar__durum=YAYIN_DURUMU_YAYINDA),
            distinct=True,
        ),
        'begeni_sayisi': Count('begenenler', distinct=True),
    }


def _icerik_liste_qs(tur):
    return (
        Icerik.published.filter(tur=tur)
        .select_related('yazar__profil', 'kategori')
        .prefetch_related('begenenler', 'kaydedenler')
        .annotate(**_published_count_annotations())
        .order_by('-tarih')
    )


def _icerik_goruntuleyebilir(user, icerik):
    if icerik.yayinda_mi:
        return True
    if not getattr(user, 'is_authenticated', False):
        return False
    return bool(user.is_superuser or user.is_staff or icerik.yazar_id == user.pk)


def _icerik_detay_qs():
    return (
        Icerik.objects.select_related('yazar__profil', 'kategori')
        .prefetch_related('begenenler', 'kaydedenler')
        .annotate(**_published_count_annotations())
    )


def _baslat_email_degisimi(request, user, new_email):
    email_address, _created = EmailAddress.objects.get_or_create(
        user=user,
        email=new_email,
        defaults={'verified': False, 'primary': False},
    )
    if email_address.verified:
        email_address.set_as_primary(conditional=False)
        return False
    email_address.send_confirmation(request, signup=False)
    return True


class MobileAppRedirect(HttpResponseRedirect):
    allowed_schemes = ['http', 'https', 'fitrehber']


def _mobile_oauth_params_from_get(request):
    """GET parametrelerinden state ve code_challenge okur ve doğrular."""
    state = request.GET.get('state', '').strip()
    code_challenge = request.GET.get('code_challenge', '').strip()
    if not MOBILE_OAUTH_STATE_RE.fullmatch(state):
        return None, None, 'Geçersiz mobil giriş state değeri.'
    if not MOBILE_OAUTH_CHALLENGE_RE.fullmatch(code_challenge):
        return None, None, 'Geçersiz mobil giriş code challenge değeri.'
    return state, code_challenge, None


def _mobile_oauth_params_from_session(request):
    """Django session'dan state ve code_challenge okur, doğrular ve temizler."""
    state = (request.session.pop('mobile_oauth_state', '') or '').strip()
    code_challenge = (request.session.pop('mobile_oauth_code_challenge', '') or '').strip()
    if not state or not code_challenge:
        return None, None, None          # session'da veri yok → fallback'e düş
    if not MOBILE_OAUTH_STATE_RE.fullmatch(state):
        return None, None, 'Geçersiz mobil giriş state değeri.'
    if not MOBILE_OAUTH_CHALLENGE_RE.fullmatch(code_challenge):
        return None, None, 'Geçersiz mobil giriş code challenge değeri.'
    return state, code_challenge, None


def _validate_mobile_oauth_redirect_uri(raw):
    """Mobil/web OAuth dönüş adresini doğrular (open redirect koruması).

    - Boş/None → varsayılan native deep link (eski uygulama sürümleriyle uyum).
    - fitrehber://oauth/callback → native uygulama, kabul.
    - http(s) + localhost / 127.0.0.1 → Flutter web geliştirme ortamı, kabul.
    - http(s) + settings.MOBILE_OAUTH_WEB_ORIGINS içindeki origin → prod web, kabul.
    - Diğer her şey → None (geçersiz, çağıran 400 döndürmeli).

    Dönen değer query/fragment'tan arındırılmış, yeniden kurulmuş temiz adrestir.
    """
    if not raw:
        return MOBILE_OAUTH_NATIVE_REDIRECT
    raw = raw.strip()
    if raw == MOBILE_OAUTH_NATIVE_REDIRECT:
        return MOBILE_OAUTH_NATIVE_REDIRECT
    parts = urlsplit(raw)
    if parts.scheme in ('http', 'https') and parts.hostname:
        # Temiz adres: yalnız scheme + netloc + path; query/fragment atılır.
        clean = f"{parts.scheme}://{parts.netloc}{parts.path or '/'}"
        host = parts.hostname.lower()
        if host in ('localhost', '127.0.0.1'):
            return clean
        allowed = getattr(settings, 'MOBILE_OAUTH_WEB_ORIGINS', ())
        if f"{parts.scheme}://{parts.netloc}" in allowed:
            return clean
    return None


def mobile_google_start(request):
    state, code_challenge, error = _mobile_oauth_params_from_get(request)
    if error:
        return HttpResponse(error, status=400)

    redirect_uri = _validate_mobile_oauth_redirect_uri(request.GET.get('redirect_uri'))
    if redirect_uri is None:
        return HttpResponse('Geçersiz mobil giriş redirect_uri değeri.', status=400)

    # Parametreleri session'a kaydet — allauth yönlendirmesi sırasında
    # URL query string kaybolsa bile callback'te session'dan okunabilecek.
    request.session['mobile_oauth_state'] = state
    request.session['mobile_oauth_code_challenge'] = code_challenge
    request.session['mobile_oauth_redirect_uri'] = redirect_uri

    # next URL'e artık parametreleri eklemiyoruz, session'dan okunacak.
    # Yine de geriye uyumluluk için query string'i de bırakıyoruz.
    next_query = urlencode({
        'state': state,
        'code_challenge': code_challenge,
        'redirect_uri': redirect_uri,
    })
    next_url = f"{reverse('mobile_auth_callback')}?{next_query}"
    login_query = urlencode({
        'process': 'login',
        'next': next_url,
    })
    login_url = f"{reverse('google_login')}?{login_query}"
    return redirect(login_url)


@login_required(login_url='/giris/')
def mobile_auth_callback(request):
    import traceback as _tb
    try:
        # Öncelik: session'dan oku (allauth yönlendirmesi query string'i kaybetse bile çalışır)
        state, code_challenge, error = _mobile_oauth_params_from_session(request)
        if state is None and error is None:
            # Session'da veri yoksa GET parametrelerine fallback (geriye uyumluluk)
            state, code_challenge, error = _mobile_oauth_params_from_get(request)
        if error:
            return HttpResponse(error, status=400)

        # redirect_uri: önce session, sonra GET fallback — her durumda yeniden doğrula.
        redirect_uri_raw = (
            request.session.pop('mobile_oauth_redirect_uri', '')
            or request.GET.get('redirect_uri', '')
        )
        redirect_uri = _validate_mobile_oauth_redirect_uri(redirect_uri_raw)
        if redirect_uri is None:
            return HttpResponse('Geçersiz mobil giriş redirect_uri değeri.', status=400)

        MobileOAuthCode.objects.filter(
            created_at__lt=timezone.now() - MOBILE_OAUTH_CODE_TTL,
        ).delete()
        MobileOAuthCode.objects.filter(user=request.user, state=state).delete()
        oauth_code = MobileOAuthCode.objects.create(
            user=request.user,
            code=secrets.token_urlsafe(32),
            state=state,
            code_challenge=code_challenge,
        )
        callback_query = urlencode({
            'code': oauth_code.code,
            'state': state,
        })

        if redirect_uri.startswith('fitrehber://'):
            # Native uygulama: deep link'i güzel ara sayfayla tetikle
            # (Chrome Custom Tabs redirect engelini aşmak için).
            callback_url = f"{redirect_uri}?{callback_query}"
            return render(request, 'mobile_redirect.html', {'callback_url': callback_url})

        # Flutter web: doğrudan 302 ile uygulamanın kendi URL'ine dön.
        separator = '&' if '?' in redirect_uri else '?'
        return redirect(f"{redirect_uri}{separator}{callback_query}")
    except Exception as exc:
        import logging
        logging.getLogger(__name__).exception("mobile_auth_callback failed")
        if settings.DEBUG:
            return HttpResponse(
                f"DEBUG mobile_auth_callback:\n\n{_tb.format_exc()}",
                status=500,
                content_type='text/plain',
            )
        return HttpResponse("Google giriş işlemi tamamlanamadı.", status=500)

# --- ANA SAYFA ---
def anasayfa(request):
    # Kategorileri menü için çekiyoruz
    kategoriler = Kategori.objects.all()
    secili_kategori = request.GET.get('kategori')

    icerik_listesi = _icerik_liste_qs('haber')

    # Eğer kategori seçildiyse filtrele
    if secili_kategori:
        icerik_listesi = icerik_listesi.filter(kategori__id=secili_kategori)
    
    # Sayfalama (6'şarlı)
    paginator = Paginator(icerik_listesi, 6) 
    page = request.GET.get('page')
    try:
        icerikler = paginator.page(page)
    except PageNotAnInteger:
        icerikler = paginator.page(1)
    except EmptyPage:
        icerikler = paginator.page(paginator.num_pages)

    context = {
        'icerikler': icerikler,
        'kategoriler': kategoriler,
        'secili_kategori': int(secili_kategori) if secili_kategori else None,
        'seo_title': getattr(settings, 'DEFAULT_SEO_TITLE', 'FitRehber'),
        'seo_description': getattr(settings, 'DEFAULT_SEO_DESCRIPTION', ''),
    }

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return render(request, '_anasayfa_icerik.html', context)

    return render(request, 'anasayfa.html', context)

# --- FORUM SAYFASI ---
def forum_sayfasi(request):
    # Kategorileri menü için çekiyoruz
    kategoriler = Kategori.objects.all()
    secili_kategori = request.GET.get('kategori')

    icerik_listesi = _icerik_liste_qs('soru')
    
    # Kategori filtresi
    if secili_kategori:
        icerik_listesi = icerik_listesi.filter(kategori__id=secili_kategori)
    
    # Sayfalama (10'arlı)
    paginator = Paginator(icerik_listesi, 10)
    page = request.GET.get('page')
    try:
        icerikler = paginator.page(page)
    except PageNotAnInteger:
        icerikler = paginator.page(1)
    except EmptyPage:
        icerikler = paginator.page(paginator.num_pages)

    context = {
        'icerikler': icerikler,
        'kategoriler': kategoriler,
        'secili_kategori': int(secili_kategori) if secili_kategori else None,
        'seo_title': 'FitRehber Topluluk | Fitness Soruları ve Deneyim Paylaşımı',
        'seo_description': (
            'FitRehber Topluluk; antrenman, beslenme, supplement ve sağlıklı yaşam '
            'konularında soru sorup deneyim paylaşabileceğiniz fitness forumudur.'
        ),
    }

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return render(request, '_forum_icerik.html', context)

    return render(request, 'forum.html', context)

# --- DETAY SAYFASI ---
def detay_eski_yonlendir(request, id):
    """Eski /detay/<id>/ adreslerini kalici (301) olarak slug URL'ye yonlendirir."""
    icerik = get_object_or_404(Icerik.objects.only('id', 'slug', 'tur', 'baslik', 'durum', 'yazar_id'), id=id)
    if not _icerik_goruntuleyebilir(request.user, icerik):
        raise Http404()
    hedef = icerik.get_absolute_url()
    if request.META.get('QUERY_STRING'):
        hedef = f"{hedef}?{request.META['QUERY_STRING']}"
    return HttpResponsePermanentRedirect(hedef)


@check_ban
def detay(request, slug):
    icerik = get_object_or_404(_icerik_detay_qs(), slug=slug)
    if not _icerik_goruntuleyebilir(request.user, icerik):
        raise Http404()

    # Kanonik URL kontrolu: soru /makale/ altinda (veya tersi) acilirsa 301 ile duzelt.
    if request.method == 'GET' and request.path != icerik.get_absolute_url():
        hedef = icerik.get_absolute_url()
        if request.META.get('QUERY_STRING'):
            hedef = f"{hedef}?{request.META['QUERY_STRING']}"
        return HttpResponsePermanentRedirect(hedef)

    id = icerik.id

    if request.method == 'POST':
        if not request.user.is_authenticated:
            if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                return JsonResponse(
                    {'success': False, 'mesaj': 'Yorum yapmak için giriş yapmalısınız.'},
                    status=401,
                )
            return redirect_to_login(request.get_full_path(), login_url='/giris/')

        # --- SUSTURULMA KONTROLÜ (SADECE YORUM YAPMAYA ÇALIŞIRSA ÇALIŞIR) ---
        if hasattr(request.user, 'profil') and request.user.profil.timeout_until and request.user.profil.timeout_until > timezone.now():
            if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                return JsonResponse({'success': False, 'mesaj': 'Geçici olarak susturulduğunuz için yorum yapamazsınız.'}, status=403)
            
            messages.error(request, "Geçici olarak susturulduğunuz için yorum yapamazsınız.")
            return redirect(icerik.get_absolute_url())
        # --------------------------------------------------------------------

        form = YorumFormu(request.POST)
        if form.is_valid():
            yorum = form.save(commit=False)
            yorum.icerik = icerik
            yorum.yazar = request.user
            
            # EĞER BİR YANITSA, BABASININ BU İÇERİĞE AİT OLDUĞUNU DOĞRULA
            parent_id = request.POST.get('parent_id')
            if parent_id:
                if Yorum.published.filter(id=parent_id, icerik=icerik).exists():
                    yorum.parent_id = parent_id
                else:
                    # Hatalı/hileli parent_id → root yorum olarak kaydet
                    yorum.parent_id = None
            
            yorum.save()

            # AJAX İsteği mi?
            if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                from django.template.loader import render_to_string
                
                depth = yorum.depth

                # İçerik türüne göre doğru yorum kartı şablonunu seç
                comment_template = 'yorum_karti_soru.html' if icerik.tur == 'soru' else 'yorum_karti.html'

                yorum_html = render_to_string(comment_template, {
                    'yorum': yorum,
                    'user': request.user,
                    'icerik': icerik,
                    'depth': depth
                }, request=request)

                return JsonResponse({
                    'success': True,
                    'html': yorum_html,
                    'parent_id': parent_id,
                    'mesaj': "Yorumunuz başarıyla eklendi."
                })

            # Yeni yorumun ID'sine göre anchor (çapa) ekleyerek sayfayı oraya kaydır
            anchor = f"#cevap-{yorum.id}" if icerik.tur == 'soru' else f"#comment-{yorum.id}"
            return redirect(icerik.get_absolute_url() + anchor)
    else:
        form = YorumFormu()

    # Yorumları filtrele (Odaklanma mantığı)
    odak_id = request.GET.get('odak')
    if odak_id:
        # Sadece odaklanılan yorumu (ve dolaylı olarak altlarını) göster
        # Burada tek elemanlı bir liste veya queryset döndürüyoruz
        yorumlar = Yorum.published.filter(
            id=odak_id,
            icerik=icerik,
        ).select_related('yazar__profil')
        is_focus_mode = True
    else:
        # Varsayılan: Sadece ana yorumları (parent'ı olmayanları) gönder
        # Template içindeki "if not yorum.parent" kontrolüne gerek kalmayacak (veya zararı olmaz)
        # Ama icerik.yorumlar.all yerine bunu kullanacağız
        yorumlar = icerik.yorumlar.filter(parent=None, durum=YAYIN_DURUMU_YAYINDA).select_related('yazar__profil').prefetch_related(
            'begenenler',
        ).order_by('-tarih')
        is_focus_mode = False

    # Tüm yorumların alt yanıt sayılarını tek seferde hazırla (N+1 önleme)
    counts_map = cache.get_or_set(
        f'yorum_reply_counts_{icerik.id}',
        lambda: Yorum.get_reply_counts_map(icerik.id),
        300,
    )
    for y in yorumlar:
        y._reply_count = counts_map.get(y.id, 0)

    # Eğer içerik türü 'soru' ise farklı, 'haber' ise eski şablonu kullan
    template_name = 'detay_soru.html' if icerik.tur == 'soru' else 'detay.html'
    seo_title = (
        f"{icerik.baslik} | FitRehber Topluluk"
        if icerik.tur == 'soru'
        else f"{icerik.baslik} | FitRehber"
    )
    seo_structured_data = None
    if icerik.yayinda_mi:
        seo_structured_data = (
            discussion_posting_json_ld(icerik, yorumlar)
            if icerik.tur == 'soru'
            else blog_posting_json_ld(icerik)
        )

    # Breadcrumb JSON-LD oluştur
    if icerik.tur == 'soru':
        seo_breadcrumb = breadcrumb_json_ld([
            {'name': 'Ana Sayfa', 'url': '/'},
            {'name': 'Forum', 'url': reverse('forum')},
            {'name': icerik.baslik, 'url': icerik.get_absolute_url()},
        ])
    else:
        seo_breadcrumb = breadcrumb_json_ld([
            {'name': 'Ana Sayfa', 'url': '/'},
            {'name': 'Blog', 'url': '/'},
            {'name': icerik.baslik, 'url': icerik.get_absolute_url()},
        ])

    return render(request, template_name, {
        'icerik': icerik,
        'form': form,
        'yorumlar': yorumlar,
        'is_focus_mode': is_focus_mode,
        'now': timezone.now(),
        'seo_title': seo_title,
        'seo_description': content_description(icerik),
        'seo_image': content_image_url(icerik),
        'seo_structured_data': seo_structured_data,
        'seo_breadcrumb': seo_breadcrumb,
    })
    
# --- KULLANICI İŞLEMLERİ ---
def kayit_ol(request):
    if request.method == 'POST':
        form = KullaniciKayitFormu(request.POST)
        if form.is_valid():
            if is_signup_limited(request):
                messages.error(
                    request,
                    "Bu cihazdan son 24 saat içinde çok fazla hesap oluşturuldu. "
                    "Lütfen daha sonra tekrar deneyin.",
                )
                return render(request, 'kayit.html', {'form': form})

            user = form.save(commit=False)
            user.is_active = False
            user.save()

            email_address, _ = EmailAddress.objects.update_or_create(
                user=user,
                email=user.email,
                defaults={'verified': False, 'primary': True},
            )
            
            try:
                email_address.send_confirmation(request, signup=True)
            except Exception as e:
                import logging
                logging.getLogger(__name__).error(f"E-posta onay linki gönderilemedi: {e}")
                user.delete()
                messages.error(
                    request,
                    "Doğrulama e-postası şu anda gönderilemedi. Lütfen biraz sonra tekrar deneyin.",
                )
                return render(request, 'kayit.html', {'form': form})

            increment_signup_count(request)

            # Sayfada kal, modal göster
            registered_at_ts = int(user.date_joined.timestamp())
            return render(request, 'kayit.html', {
                'form': KullaniciKayitFormu(),
                'verification_pending': True,
                'pending_email': user.email,
                'registered_at_ts': registered_at_ts,
            })
    else:
        initial_email = request.GET.get('email', '').strip()
        form = KullaniciKayitFormu(initial={'email': initial_email})
    return render(request, 'kayit.html', {'form': form})

def _form_control_class(form):
    """Bootstrap sinifini alanlara ekler (GET ve basarisiz POST'ta ayni gorunum)."""
    for field in form.fields.values():
        field.widget.attrs['class'] = 'form-control'
    return form


def giris_yap(request):
    if request.method == 'POST':
        form = AuthenticationForm(request, data=request.POST)

        # Mutlu yol once: AuthenticationForm zaten authenticate() cagirip
        # parolayi dogruluyor. get_user() o kullaniciyi dondurur; tekrar
        # authenticate() cagirmak ayni hash'i bir kez daha hesaplatirdi.
        if form.is_valid():
            user = form.get_user()
            if user is not None:
                # Banlı kullanıcı kontrolü - giriş yapmasını engelle
                if hasattr(user, 'profil') and user.profil.is_banned:
                    return render(request, 'banli.html', {'banned_username': user.username}, status=403)
                login(request, user)
                messages.info(request, f"Hoş geldin {user.get_username()}!")
                return redirect('anasayfa')

        # Buradan asagisi YALNIZCA form basarisiz oldugunda calisir.
        #
        # Django'nun ModelBackend'i is_active=False kullanicilarda None doner,
        # yani "parola yanlis" ile "parola dogru ama e-posta dogrulanmamis"
        # ayni sekilde basarisiz gorunur. Dogrulama bekleyen kullaniciya modal
        # gosterebilmek icin bu ayrimi el ile yapmamiz gerekiyor.
        #
        # Kontrol bilerek form dogrulamasindan SONRAYA alindi: eskiden her POST'ta
        # kosuyordu ve (a) rastgele bir kullanici adi icin "kayitli mi" bilgisini
        # sizdiriyor, (b) form'un kendi hash hesabina ek olarak ikinci bir pahali
        # hash hesaplatarak CPU tuketme vektoru aciyordu.
        username = request.POST.get('username', '')
        password = request.POST.get('password', '')

        check_user = User.objects.filter(username=username, is_active=False).first()
        if check_user and check_user.check_password(password):
            registered_at_ts = int(check_user.date_joined.timestamp())
            return render(request, 'giris.html', {
                'form': _form_control_class(AuthenticationForm()),
                'verification_pending': True,
                'pending_email': check_user.email,
                'registered_at_ts': registered_at_ts,
            })
    else:
        form = AuthenticationForm()

    return render(request, 'giris.html', {'form': _form_control_class(form)})


@require_POST
def cikis_yap(request):
    logout(request)
    messages.info(request, "Çıkış yapıldı.")
    return redirect('anasayfa')

# --- İÇERİK EKLEME VE SİLME ---
@login_required(login_url='/giris/')
def onboarding(request):
    profil, _ = Profil.objects.get_or_create(user=request.user)
    if profil.is_onboarded:
        return redirect('anasayfa')

    if request.method == 'POST':
        form = OnboardingForm(request.POST, instance=profil, user=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, "Profil kurulumun tamamlandı. Hoş geldin!")
            return redirect('anasayfa')
    else:
        form = OnboardingForm(instance=profil, user=request.user)

    return render(request, 'onboarding.html', {'form': form})


@login_required(login_url='/giris/') 
@check_ban
@check_timeout
def icerik_ekle(request):
    # URL üzerindeki tür bilgisini al (haber mi soru mu?)
    gelen_tur = request.GET.get('tur', 'soru') # Varsayılan: soru
    
    # --- YETKİ KONTROLÜ (KRİTİK) ---
    # Haber paylaşma yetkisi sadece süper kullanıcılardadır.
    if gelen_tur == 'haber' and not request.user.is_superuser:
        log_ihlali(request) # Logla
        return render(request, 'yetkisiz_erisim.html', {'now': timezone.now()})

    if request.method == 'POST':
        form = IcerikFormu(request.POST, request.FILES, user=request.user)
        if form.is_valid():
            yeni_icerik = form.save(commit=False)
            yeni_icerik.yazar = request.user
            
            # Formda olmayan 'tur' alanını burada kontrollü set ediyoruz
            if request.user.is_superuser:
                # Admin her iki türü de paylaşabilir, query param neyse o olur
                yeni_icerik.tur = gelen_tur
            else:
                # Normal kullanıcı her halükarda 'soru' paylaşır (Bypass koruması)
                yeni_icerik.tur = 'soru'
                
            yeni_icerik.save()
            messages.success(request, "İçeriğin başarıyla paylaşıldı!")
            return redirect(yeni_icerik.get_absolute_url())
    else:
        form = IcerikFormu(user=request.user)
    return render(request, 'ekle.html', {'form': form, 'now': timezone.now()})

@login_required(login_url='/giris/')
@check_ban
@check_timeout
@require_POST
def icerik_sil(request, id):
    icerik = get_object_or_404(Icerik, id=id)
    if not request.user.is_superuser and icerik.yazar != request.user:
        log_ihlali(request) # Logla
        return render(request, 'yetkisiz_erisim.html', {'now': timezone.now()})
    tur = icerik.tur
    icerik.delete()
    messages.success(request, "İçerik başarıyla silindi.")
    
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        redirect_url = reverse('forum') if tur == 'soru' else reverse('anasayfa')
        return JsonResponse({'success': True, 'mesaj': 'İçerik başarıyla silindi.', 'redirect_url': redirect_url})

    if tur == 'soru':
        return redirect('forum')
    else:
        return redirect('anasayfa')

# --- İÇERİK DÜZENLEME ---
@login_required(login_url='/giris/')
@check_ban
@check_timeout
def icerik_duzenle(request, id):
    icerik = get_object_or_404(Icerik, id=id)

    # Yetki kontrolü: Sadece yazar veya admin düzenleyebilir
    if not request.user.is_superuser and icerik.yazar != request.user:
        log_ihlali(request)
        return render(request, 'yetkisiz_erisim.html', {'now': timezone.now()})

    if request.method == 'POST':
        form = IcerikFormu(request.POST, request.FILES, instance=icerik, user=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, "İçerik başarıyla güncellendi!")
            return redirect(icerik.get_absolute_url())
    else:
        form = IcerikFormu(instance=icerik, user=request.user)

    return render(request, 'ekle.html', {
        'form': form,
        'now': timezone.now(),
        'edit_mode': True,
        'icerik': icerik,
    })

# --- PROFİL İŞLEMLERİ ---
def _profile_content_queryset(profil_sahibi, content_type):
    if content_type == 'paylasim':
        return Icerik.published.filter(yazar=profil_sahibi).select_related(
            'yazar__profil',
            'kategori',
        ).order_by('-tarih')
    if content_type == 'kaydedilen':
        return profil_sahibi.kaydedilen_icerikler.filter(durum=YAYIN_DURUMU_YAYINDA).select_related(
            'yazar__profil',
            'kategori',
        ).order_by('-tarih')
    if content_type == 'begeni':
        liked_comments = profil_sahibi.begendigi_yorumlar.filter(
            durum=YAYIN_DURUMU_YAYINDA,
            icerik__durum=YAYIN_DURUMU_YAYINDA,
        ).select_related(
            'yazar__profil',
            'icerik',
        )
        liked_contents = profil_sahibi.begendigi_icerikler.filter(durum=YAYIN_DURUMU_YAYINDA).select_related(
            'yazar__profil',
            'kategori',
        )
        items = [
            {'kind': 'yorum', 'obj': yorum, 'tarih': yorum.tarih}
            for yorum in liked_comments
        ]
        items.extend(
            {'kind': 'icerik', 'obj': icerik, 'tarih': icerik.tarih}
            for icerik in liked_contents
        )
        return sorted(items, key=lambda item: item['tarih'], reverse=True)
    return Icerik.objects.none()


def _paginate_profile_content(queryset, page_number):
    paginator = Paginator(queryset, PROFILE_CONTENT_PAGE_SIZE)
    return paginator.get_page(page_number or 1)


def _format_metric(value, suffix="", fraction_digits=0):
    if value is None:
        return None

    numeric = float(value)
    if numeric.is_integer() and fraction_digits == 0:
        text = f"{int(numeric)}"
    else:
        text = f"{numeric:.{fraction_digits}f}".rstrip("0").rstrip(".")

    return f"{text} {suffix}".strip()


def _build_biometric_summary(profil):
    height = float(profil.boy) if profil.boy else None
    weight = float(profil.kilo) if profil.kilo else None
    target = float(profil.hedef_kilo) if profil.hedef_kilo else None

    bmi = None
    bmi_category = "Eksik veri"
    if height and weight and height > 0:
        meters = height / 100
        bmi = weight / (meters * meters)
        if bmi < 18.5:
            bmi_category = "Düşük"
        elif bmi < 25:
            bmi_category = "Dengeli"
        elif bmi < 30:
            bmi_category = "Yüksek"
        else:
            bmi_category = "Çok yüksek"

    # Yolculuk-bazli progress (mobile profile_screen.dart ile birebir ayni):
    #   toplam_yol  = |baslangic - hedef|
    #   gidilen_yol = if hedef_asagi: (baslangic - mevcut), else (mevcut - baslangic)
    #   progress    = clamp(gidilen / toplam, 0, 1) * 100
    # baslangic_kilo NULL ise fallback olarak mevcut kilo alinir; bu durumda
    # gidilen=0 olur, progress=0. Kullanici yolun basinda.
    has_goal = bool(weight and target and target > 0)
    target_progress = 0
    target_status = "Hedef kilo eklenmedi"
    if has_goal:
        raw_start = float(profil.baslangic_kilo) if profil.baslangic_kilo else None
        start = raw_start if raw_start and raw_start > 0 else weight
        total_path = abs(start - target)
        difference = abs(weight - target)
        formatted_difference = _format_metric(difference, "kg", 1)

        if difference < 0.1:
            # Mevcut == hedef → barı dolu goster, status sabit.
            target_status = "Hedef kilodasın"
            target_progress = 100
        elif total_path < 0.05:
            # Baslangic = hedef ama mevcut farkli (sapma) → progress hesaplanamaz.
            target_progress = 0
            if weight > target:
                target_status = f"Hedefe {formatted_difference} kaldı"
            else:
                target_status = f"Hedefe {formatted_difference} artış kaldı"
        else:
            going_down = target < start
            traveled = (start - weight) if going_down else (weight - start)
            ratio = max(0.0, min(1.0, traveled / total_path))
            target_progress = int(round(ratio * 100))
            if weight > target:
                target_status = f"Hedefe {formatted_difference} kaldı"
            else:
                target_status = f"Hedefe {formatted_difference} artış kaldı"

    return {
        "height": _format_metric(height, "cm"),
        "weight": _format_metric(weight, "kg", 1),
        "target": _format_metric(target, "kg", 1),
        "goal": profil.fitness_hedefi,
        "birth_date": profil.dogum_tarihi,
        "bmi": _format_metric(bmi, "", 1),
        "bmi_category": bmi_category,
        "has_goal": has_goal,
        "target_progress": target_progress,
        "target_status": target_status,
    }


def profil_sayfasi(request, username):
    from .models import GunlukAktivite, Aktivite
    profil_sahibi = get_object_or_404(User.objects.select_related('profil'), username=username)
    # Profil yoksa 404 değil, signal ile oluşturulmuş olmalı
    if not hasattr(profil_sahibi, 'profil'):
        Profil.objects.get_or_create(user=profil_sahibi)
    
    icerikler = _profile_content_queryset(profil_sahibi, 'paylasim')
    profile_content_page = _paginate_profile_content(icerikler, 1)
    toplam_icerik_sayisi = profile_content_page.paginator.count
    
    # Bugün (Local time ile)
    today = timezone.localtime(timezone.now()).date()
    gunluk_veriler = []
    
    # Kullanıcının kayıt tarihi (Local time ile)
    join_date = timezone.localtime(profil_sahibi.date_joined).date()
    # 30 gün öncesi
    thirty_days_ago = today - timedelta(days=29)
    
    # Başlangıç tarihini belirle: Eğer üyelik yeni ise üyelik tarihi, eskiyse 30 gün öncesi
    if join_date > thirty_days_ago:
        start_date = join_date
    else:
        start_date = thirty_days_ago
        
    # Kaç gün göstereceğimizi hesapla
    days_to_show = (today - start_date).days + 1 # +1 çünkü bugün de dahil
    
    # Döngü aralığını belirle
    # range(days_to_show - 1, -1, -1) -> [N-1, ..., 0]
    # today - timedelta(0) = today
    
    son_gunler = [today - timedelta(days=i) for i in range(days_to_show - 1, -1, -1)]
    
    aktiviteler = GunlukAktivite.objects.filter(
        user=profil_sahibi, 
        tarih__gte=son_gunler[0]
    ).values('tarih', 'sure_dk')
    
    aktivite_sozlugu = {a['tarih']: a['sure_dk'] for a in aktiviteler}
    
    aylar_tr = {
        1: 'Oca', 2: 'Şub', 3: 'Mar', 4: 'Nis', 5: 'May', 6: 'Haz',
        7: 'Tem', 8: 'Ağu', 9: 'Eyl', 10: 'Eki', 11: 'Kas', 12: 'Ara'
    }

    for tarih in son_gunler:
        sure = aktivite_sozlugu.get(tarih, 0)
        tarih_formatli = f"{tarih.day} {aylar_tr[tarih.month]}"
        gunluk_veriler.append({
            'tarih': tarih_formatli,
            'gun': tarih.day,
            'ay': aylar_tr[tarih.month],
            'sure': sure
        })
    
    # Ortalama hesapla
    # Artık 30'a değil, geçen gün sayısına bölüyoruz (daha mantıklı)
    toplam_sure = sum(d['sure'] for d in gunluk_veriler)
    bolen = len(gunluk_veriler) if len(gunluk_veriler) > 0 else 1
    gunluk_ortalama = int(toplam_sure / bolen)

    toplam_begeni_cache_key = f"profil:{profil_sahibi.id}:toplam_begeni"
    toplam_begeni = cache.get(toplam_begeni_cache_key)
    if toplam_begeni is None:
        toplam_begeni = Yorum.published.filter(yazar=profil_sahibi).aggregate(
            total=Count('begenenler')
        )['total'] or 0
        cache.set(toplam_begeni_cache_key, toplam_begeni, 300)

    toplam_soru = icerikler.filter(tur='soru').count()
    toplam_yorum = Yorum.published.filter(yazar=profil_sahibi).count()

    # 3. Şart: Yaptığı Beğeniler (yorum + içerik beğenileri)
    yapilan_begeni_sayisi = (
        profil_sahibi.begendigi_yorumlar.filter(
            durum=YAYIN_DURUMU_YAYINDA,
            icerik__durum=YAYIN_DURUMU_YAYINDA,
        ).count()
        + profil_sahibi.begendigi_icerikler.filter(durum=YAYIN_DURUMU_YAYINDA).count()
    )

    # --- ROZET İLERLEMELERİ (YENİ MANTIK) ---
    def calc_progress(current, target):
        if target == 0: return 0
        if current >= target: return 100
        return int((current / target) * 100)

    # Eşikler tek kaynaktan: posts_rozet tablosu (yoksa sabit varsayılanlar).
    h = rozet_hedefleri()

    # Aktif Rozeti İçin Detaylı İlerlemeler
    aktif_progress_soru = calc_progress(toplam_soru, h['aktif']['soru'])
    aktif_progress_yorum = calc_progress(toplam_yorum, h['aktif']['yorum'])
    aktif_progress_begeni = calc_progress(yapilan_begeni_sayisi, h['aktif']['begeni'])

    # Ana ilerleme çubuğu için EN DÜŞÜK olanı baz alıyoruz (Biri bile eksikse rozet açılmaz)
    aktif_genel_progress = min(aktif_progress_soru, aktif_progress_yorum, aktif_progress_begeni)

    rozetler = {
        'ilk_adim': calc_progress(toplam_soru, h['ilk_adim']['soru']),

        'aktif': aktif_genel_progress,
        'aktif_detay': {
            'soru': aktif_progress_soru,
            'yorum': aktif_progress_yorum,
            'begeni': aktif_progress_begeni
        },

        'begenme': calc_progress(yapilan_begeni_sayisi, h['begenme']['begeni']),

        'populer': calc_progress(toplam_soru, h['populer']['soru']),
        'konuskan': calc_progress(toplam_yorum, h['konuskan']['yorum']),

        'vip_soru': calc_progress(toplam_soru, h['vip']['soru']),
        'vip_yorum': calc_progress(toplam_yorum, h['vip']['yorum']),
        'vip_begeni': calc_progress(yapilan_begeni_sayisi, h['vip']['begeni']),
    }

    # --- ÖZEL ROZETLER (admin panelinden eklenenler) ---
    # fitrehber-api ile parite: posts_rozet'teki aktif, yerleşik-olmayan kayıtlar
    # profil sayfasında da dinamik kart olarak gösterilir.
    ROZET_IKON_EMOJI = {
        'target': '🎯', 'star': '⭐', 'heart': '❤️',
        'chat': '💬', 'flame': '🔥', 'crown': '👑',
    }
    METRIK_ETIKETLERI = {'soru': 'Soru Sor', 'yorum': 'Yorum Yap', 'begeni': 'Beğeni At'}
    mevcut_sayilar = {'soru': toplam_soru, 'yorum': toplam_yorum, 'begeni': yapilan_begeni_sayisi}

    ozel_rozetler = []
    for ozel in Rozet.objects.filter(aktif=True).exclude(key__in=BUILTIN_ROZET_KEYS):
        metrikler = []
        for alan, hedef_degeri in (
            ('soru', ozel.hedef_soru),
            ('yorum', ozel.hedef_yorum),
            ('begeni', ozel.hedef_begeni),
        ):
            if hedef_degeri > 0:
                metrikler.append({
                    'label': METRIK_ETIKETLERI[alan],
                    'current': mevcut_sayilar[alan],
                    'target': hedef_degeri,
                    'progress': calc_progress(mevcut_sayilar[alan], hedef_degeri),
                })
        if not metrikler:
            continue
        ozel_rozetler.append({
            'isim': ozel.isim,
            'aciklama': ozel.aciklama,
            'emoji': ROZET_IKON_EMOJI.get(ozel.ikon, '🏅'),
            'progress': min(m['progress'] for m in metrikler),
            'metrikler': metrikler,
        })

    # Aktivite Akışı (Timeline) - ARTIK VERİTABANINDAN ÇEKİYORUZ
    # Aktivite modelinden son 5 kaydı getir
    aktiviteler_timeline = Aktivite.objects.filter(user=profil_sahibi).filter(
        Q(icerik__isnull=True) | Q(icerik__durum=YAYIN_DURUMU_YAYINDA),
    ).filter(
        Q(yorum__isnull=True) | Q(yorum__durum=YAYIN_DURUMU_YAYINDA),
    ).select_related(
        'icerik',
        'icerik__yazar__profil',
        'yorum',
        'yorum__yazar__profil',
    ).order_by('-tarih')[:5]
    
    # Frontend için veri hazırlığı (ikon ve renkler için)
    # Modelde bu bilgileri tutmadık, burada basitçe ekleyebiliriz veya template'de halledebiliriz.
    # Template'de halletmek daha temiz. Modelde 'tur' alanı var zaten.

    profile_about = getattr(profil_sahibi.profil, 'hakkinda', '') if hasattr(profil_sahibi, 'profil') else ''
    biyometri = _build_biometric_summary(profil_sahibi.profil)

    return render(request, 'profil.html', {
        'profil_sahibi': profil_sahibi, 
        'icerikler': profile_content_page.object_list,
        'profile_content_items': profile_content_page.object_list,
        'profile_content_page': profile_content_page,
        'profile_content_total_pages': profile_content_page.paginator.num_pages,
        'profile_content_total_count': profile_content_page.paginator.count,
        'toplam_icerik_sayisi': toplam_icerik_sayisi,
        'gunluk_aktivite_verisi': gunluk_veriler,
        'gunluk_ortalama': gunluk_ortalama,
        'toplam_soru': toplam_soru,
        'toplam_yorum': toplam_yorum,
        'toplam_begeni': toplam_begeni,
        'yapilan_begeni_sayisi': yapilan_begeni_sayisi,
        'rozetler': rozetler,
        'rozet_hedefleri': h,
        'ozel_rozetler': ozel_rozetler,
        'aktiviteler_timeline': aktiviteler_timeline,
        'biyometri': biyometri,
        'seo_title': f"{profil_sahibi.username} | FitRehber Profili",
        'seo_description': clean_text(
            profile_about or f"{profil_sahibi.username} kullanıcısının FitRehber profilini ve paylaşımlarını inceleyin.",
            max_chars=160,
        ),
    })


def profil_icerikleri(request, username):
    profil_sahibi = get_object_or_404(User.objects.select_related('profil'), username=username)
    content_type = request.GET.get('type', 'paylasim')
    if content_type not in PROFILE_CONTENT_TYPES:
        return JsonResponse({'error': 'Geçersiz içerik türü.'}, status=400)

    if content_type in {'kaydedilen', 'begeni'} and request.user != profil_sahibi:
        return JsonResponse({'error': 'Bu listeyi sadece profil sahibi görebilir.'}, status=403)

    page_obj = _paginate_profile_content(
        _profile_content_queryset(profil_sahibi, content_type),
        request.GET.get('page', 1),
    )
    html = render_to_string(
        '_profil_content_items.html',
        {
            'content_type': content_type,
            'content_items': page_obj.object_list,
            'profil_sahibi': profil_sahibi,
        },
        request=request,
    )

    return JsonResponse({
        'html': html,
        'type': content_type,
        'page': page_obj.number,
        'total_pages': page_obj.paginator.num_pages,
        'total_count': page_obj.paginator.count,
        'has_previous': page_obj.has_previous(),
        'has_next': page_obj.has_next(),
    })

@login_required(login_url='/giris/')
def profil_duzenle(request):
    profil, created = Profil.objects.get_or_create(user=request.user)

    if request.method == 'POST':
        eski_email = request.user.email
        user_form = KullaniciGuncellemeFormu(request.POST, instance=request.user)
        profil_form = ProfilFormu(request.POST, request.FILES, instance=profil)
        
        if user_form.is_valid() and profil_form.is_valid():
            yeni_email = user_form.cleaned_data.get('email') or ''
            user = user_form.save(commit=False)
            email_degisti = normalize_email(yeni_email) != normalize_email(eski_email)
            if email_degisti:
                user.email = eski_email
            user.save()
            profil_form.save()
            if email_degisti:
                try:
                    _baslat_email_degisimi(request, request.user, yeni_email)
                except Exception:
                    messages.error(
                        request,
                        "Doğrulama e-postası gönderilemedi. Lütfen biraz sonra tekrar dene.",
                    )
                else:
                    messages.info(
                        request,
                        f"Yeni adresini doğrulamak için {yeni_email} adresine bir bağlantı gönderdik. "
                        "Doğrulamadan mevcut e-postan değişmez.",
                    )
            else:
                messages.success(request, "Profilin başarıyla güncellendi! ✅")
            return redirect('profil_duzenle')
    else:
        user_form = KullaniciGuncellemeFormu(instance=request.user)
        profil_form = ProfilFormu(instance=profil)

    return render(request, 'profil_duzenle.html', {
        'user_form': user_form, 
        'profil_form': profil_form
    })


@login_required(login_url='/giris/')
@require_POST
def profil_foto_guncelle(request):
    profil, _ = Profil.objects.get_or_create(user=request.user)
    upload = request.FILES.get('foto')

    if not upload:
        messages.error(request, "Lütfen bir profil fotoğrafı seç.")
        return redirect('profil', username=request.user.username)

    try:
        validate_image_upload(upload, allowed_extensions=PROFILE_IMAGE_EXTENSIONS)
        old_photo = profil.foto if getattr(profil, 'foto', None) else None
        old_photo_name = old_photo.name if old_photo else ''
        optimized_photo = optimize_profile_photo(upload, upload.name)
        profil.foto = optimized_photo.file
        profil.save(update_fields=['foto'])

        new_photo_name = profil.foto.name if profil.foto else ''
        if old_photo_name and old_photo_name != new_photo_name:
            close_file_field(old_photo)
            delete_media_file(old_photo_name)
    except ValidationError as exc:
        for error in exc.messages:
            messages.error(request, error)
    except OSError:
        messages.error(request, "Profil fotoğrafı kaydedilemedi. Dosya adını değiştirip tekrar deneyin.")
    else:
        messages.success(request, "Profil fotoğrafın güncellendi.")

    return redirect('profil', username=request.user.username)


@login_required(login_url='/giris/')
@require_POST
def profil_foto_sil(request):
    profil, _ = Profil.objects.get_or_create(user=request.user)
    old_photo = profil.foto if getattr(profil, 'foto', None) else None
    old_photo_name = old_photo.name if old_photo else ''

    if not old_photo_name:
        messages.info(request, "Kaldırılacak bir profil fotoğrafın yok.")
        return redirect('profil', username=request.user.username)

    profil.foto = None
    profil.save(update_fields=['foto'])

    try:
        close_file_field(old_photo)
        delete_media_file(old_photo_name)
    except OSError:
        messages.warning(request, "Profil fotoğrafın kaldırıldı, eski dosya daha sonra temizlenebilir.")
    else:
        messages.success(request, "Profil fotoğrafın kaldırıldı.")

    return redirect('profil', username=request.user.username)

# --- BEĞENİ VE KAYDETME ---
@login_required(login_url='/giris/')
@check_ban
@check_timeout
@require_POST
def yorum_begen(request, id):
    yorum = get_object_or_404(
        Yorum.published.select_related('icerik'),
        id=id,
        icerik__durum=YAYIN_DURUMU_YAYINDA,
    )
    
    if yorum.begenenler.filter(id=request.user.id).exists():
        yorum.begenenler.remove(request.user)
        begenildi = False
    else:
        yorum.begenenler.add(request.user)
        begenildi = True
        
    # Cache invalidation: beğenilen yorumun yazarının profil cache'ini temizle
    begeni_cache_key = f"profil:{yorum.yazar.id}:toplam_begeni"
    cache.delete(begeni_cache_key)

    return JsonResponse({
        'begenildi': begenildi,
        'sayi': yorum.begenenler.count()
    })

@login_required(login_url='/giris/')
@check_ban
@check_timeout
@require_POST
def icerik_kaydet(request, id):
    icerik = get_object_or_404(Icerik.published, id=id)
    
    if icerik.kaydedenler.filter(id=request.user.id).exists():
        icerik.kaydedenler.remove(request.user)
        kaydedildi = False
    else:
        icerik.kaydedenler.add(request.user)
        kaydedildi = True
        
    return JsonResponse({'kaydedildi': kaydedildi})

@login_required(login_url='/giris/')
@check_ban
@check_timeout
@require_POST
def icerik_begen(request, id):
    icerik = get_object_or_404(Icerik.published, id=id)

    if icerik.begenenler.filter(id=request.user.id).exists():
        icerik.begenenler.remove(request.user)
        begenildi = False
    else:
        icerik.begenenler.add(request.user)
        begenildi = True

    return JsonResponse({
        'begenildi': begenildi,
        'sayi': icerik.begenenler.count(),
    })

@login_required(login_url='/giris/')
@check_ban
@check_timeout
@require_POST
def yorum_sil(request, id):
    yorum = get_object_or_404(Yorum, id=id)
    
    if request.user.is_superuser or request.user == yorum.yazar:
        icerik_url = yorum.icerik.get_absolute_url()
        yorum.delete()
        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({'success': True, 'mesaj': 'Yorum başarıyla silindi.'})
        return redirect(icerik_url)
    
    # Yetkisiz erişim - AJAX ise hata mesajı, değilse kilit ekranı
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return JsonResponse({'success': False, 'mesaj': 'Bu yorumu silme yetkiniz yok.'}, status=403)
    
    log_ihlali(request) # Logla
    return render(request, 'yetkisiz_erisim.html', {'now': timezone.now()})

# --- AKTİVİTE TAKİP ---

# Aktivite takibi api.py'a taşındı.

# --- ARAMA MOTORU (YENİ & HIZLI VERSİYON) ---
def arama(request):
    query = request.GET.get('q', '').strip()
    sonuclar_qs = Icerik.objects.none()
    
    if query:
        sonuclar_qs = Icerik.published.filter(
            Q(baslik__icontains=query) | Q(yazi__icontains=query)
        ).order_by('-tarih')
    
    paginator = Paginator(sonuclar_qs, 10)
    sayfa = request.GET.get('sayfa', 1)
    try:
        sonuclar = paginator.page(sayfa)
    except (PageNotAnInteger, EmptyPage):
        sonuclar = paginator.page(1)
    
    return render(request, 'arama.html', {'sonuclar': sonuclar, 'query': query, 'toplam_sonuc': paginator.count})

# --- KURALLAR SAYFASI ---
def kurallar(request):
    return render(request, 'kurallar.html', {
        'seo_title': 'FitRehber Topluluk Kuralları',
        'seo_description': 'FitRehber topluluğunda güvenli, saygılı ve kaynaklı bilgi paylaşımı için kurallar.',
    })


# --- YASAL / KURUMSAL SAYFALAR ---
YASAL_SAYFALAR = {
    'hakkimizda': {
        'template': 'yasal/hakkimizda.html',
        'seo_title': 'Hakkımızda | FitRehber',
        'seo_description': 'FitRehber; bilimsel kaynaklara dayanan fitness, beslenme ve supplement içerikleri üreten bağımsız bir Türkçe platformdur.',
    },
    'iletisim': {
        'template': 'yasal/iletisim.html',
        'seo_title': 'İletişim | FitRehber',
        'seo_description': 'FitRehber ekibine soru, görüş, düzeltme talebi ve iş birliği teklifleri için ulaşın.',
    },
    'gizlilik_politikasi': {
        'template': 'yasal/gizlilik_politikasi.html',
        'seo_title': 'Gizlilik Politikası | FitRehber',
        'seo_description': 'FitRehber gizlilik politikası: hangi verileri topluyoruz, nasıl kullanıyoruz ve haklarınız neler.',
    },
    'kvkk': {
        'template': 'yasal/kvkk.html',
        'seo_title': 'KVKK Aydınlatma Metni | FitRehber',
        'seo_description': 'FitRehber KVKK aydınlatma metni: kişisel verilerin işlenme amaçları, hukuki sebepleri ve haklarınız.',
    },
    'cerez_politikasi': {
        'template': 'yasal/cerez_politikasi.html',
        'seo_title': 'Çerez Politikası | FitRehber',
        'seo_description': 'FitRehber çerez politikası: zorunlu, analitik ve reklam çerezleri ile tercihlerinizi nasıl yöneteceğiniz.',
    },
    'kullanim_sartlari': {
        'template': 'yasal/kullanim_sartlari.html',
        'seo_title': 'Kullanım Şartları | FitRehber',
        'seo_description': 'FitRehber kullanım şartları: üyelik, topluluk kuralları, sorumluluk reddi ve fikri mülkiyet.',
    },
    'veri_kaynaklari': {
        'template': 'yasal/veri_kaynaklari.html',
        'seo_title': 'Veri Kaynaklari | FitRehber',
        'seo_description': 'FitRehber besin veritabaninda kullanilan veri kaynaklari ve atif bilgileri.',
    },
}


def yasal_sayfa(request, sayfa):
    bilgi = YASAL_SAYFALAR[sayfa]
    return render(request, bilgi['template'], {
        'seo_title': bilgi['seo_title'],
        'seo_description': bilgi['seo_description'],
    })


# --- KALORI HESAPLAMA ARACI (SEO odakli) ---
# SSS hem gorunur bolumde hem FAQPage JSON-LD'de kullanilir (tek kaynak).
KALORI_SSS = [
    {
        'soru': 'Günlük kalori ihtiyacı nasıl hesaplanır?',
        'cevap': 'Önce Mifflin-St Jeor formülüyle bazal metabolizma hızın (BMR) '
                 'hesaplanır; bu değer kilo, boy, yaş ve cinsiyete dayanır. Ardından '
                 'BMR, günlük hareket düzeyine göre bir aktivite çarpanıyla (1.2 ile '
                 '1.9 arası) çarpılarak toplam günlük enerji harcaman (TDEE) bulunur. '
                 'Kilonu korumak için bu kadar kalori alman gerekir.',
    },
    {
        'soru': 'Bazal metabolizma hızı (BMR) nedir?',
        'cevap': 'BMR, vücudunun tam dinlenme halindeyken (uyurken, hiç hareket '
                 'etmeden) yalnızca temel yaşamsal işlevleri sürdürmek için yaktığı '
                 'kalori miktarıdır. Günlük kalori ihtiyacının en büyük parçasıdır.',
    },
    {
        'soru': 'Kilo vermek için günde kaç kalori almalıyım?',
        'cevap': 'Sağlıklı kilo kaybı için günlük enerji harcamanın (TDEE) 250-500 '
                 'kalori altında beslenmek önerilir; bu haftada yaklaşık 0,25-0,5 kg '
                 'kayba denk gelir. Çok agresif açıklar kas kaybına ve metabolik '
                 'yavaşlamaya yol açabilir, bu yüzden kadınlarda 1200, erkeklerde 1500 '
                 'kalorinin altına inmek genelde önerilmez.',
    },
    {
        'soru': 'Vücut yağ oranı nasıl ölçülür?',
        'cevap': 'Bu araç iki yöntem sunar: Basit modda yağ oranı vücut kitle '
                 'indeksinden (Deurenberg formülü) tahmin edilir; pratiktir ama '
                 'yaklaşıktır. Detaylı modda ise yalnızca bir mezurayla yapılan US '
                 'Navy (Donanma) yöntemi kullanılır; boyun, bel ve (kadınlarda) kalça '
                 'çevresine dayanır ve yaklaşık %3-4 hata payıyla daha doğrudur.',
    },
    {
        'soru': 'Basit ile detaylı hesaplama arasındaki fark nedir?',
        'cevap': 'Basit hesaplama yaş, cinsiyet, boy, kilo ve aktivite düzeyini '
                 'kullanır; herkesin elindeki bilgilerle hızlı sonuç verir. Detaylı '
                 'hesaplama ek olarak boyun, bel ve kalça çevre ölçümlerini ister; '
                 'böylece US Navy yağ oranı ve yağsız kütleye dayanan Katch-McArdle '
                 'BMR formülüyle daha kişisel ve doğru bir sonuç üretir.',
    },
    {
        'soru': 'Hesaplanan kalori değeri ne kadar doğru?',
        'cevap': 'Formüller geniş popülasyonlarda doğrulanmış bilimsel denklemlerdir '
                 've güçlü bir başlangıç noktası verir; ancak metabolizma kişiden '
                 'kişiye değişir. En sağlıklısı, çıkan değerle 2-3 hafta beslenip '
                 'kilo değişimini gözlemleyerek hedefini ince ayara çekmektir. '
                 'Günlük takibi Beslenme sayfamızdan ücretsiz yapabilirsin.',
    },
    {
        'soru': 'Vücut kitle indeksi (VKİ) nasıl hesaplanır?',
        'cevap': 'VKİ, kilonun (kg) boyun karesine (m²) bölünmesiyle bulunur. '
                 'Hesaplayıcımız kalori sonucuyla birlikte VKİ değerini ve kategorisini '
                 '(zayıf, normal, fazla kilolu, obez) otomatik gösterir. 18,5-24,9 arası '
                 'sağlıklı kabul edilir.',
    },
    {
        'soru': 'Günde ne kadar su içmeliyim?',
        'cevap': 'Genel kural, vücut ağırlığının kilogramı başına yaklaşık 35 ml sudur; '
                 'yani 70 kg biri için günde yaklaşık 2,5 litre. Egzersiz, sıcak hava ve '
                 'yüksek protein alımı bu ihtiyacı artırır. Aracımız kişisel su ihtiyacını '
                 'da hesaplar.',
    },
    {
        'soru': 'İdeal kilom kaç olmalı?',
        'cevap': 'İdeal kilo aralığı, sağlıklı VKİ sınırlarına (18,5-24,9) denk gelen '
                 'kilo aralığıdır ve boya göre değişir. Hesaplayıcı, boyuna uygun ideal '
                 'kilo aralığını sonuç ekranında gösterir.',
    },
    {
        'soru': 'Makro (protein, karbonhidrat, yağ) dağılımı ne olmalı?',
        'cevap': 'Dengeli bir dağılım kabaca %30 protein, %45 karbonhidrat, %25 yağdır. '
                 'Kas kazanımı veya kilo verme döneminde protein oranı artırılabilir. '
                 'Aracımız her kalori hedefi için makro gramlarını üç farklı dağılım '
                 'seçeneğiyle (dengeli, yüksek protein, düşük karbonhidrat) hesaplar.',
    },
]


def kalori_hesaplama(request):
    """Kalori hesaplama aracı. GET: sayfa. POST: JS yoksa sunucuda hesaplar (fallback)."""
    sonuc = None
    hata = None
    if request.method == 'POST':
        veri = request.POST.dict()
        mod = veri.pop('mod', 'basit')
        veri.pop('csrfmiddlewaretoken', None)
        try:
            sonuc = kalori_hesaplayici.hesapla(mod, **veri)
        except kalori_hesaplayici.GirdiHatasi as exc:
            hata = str(exc)

    return render(request, 'kalori_hesaplama.html', {
        'seo_title': 'Kalori Hesaplama – Günlük Kalori İhtiyacı Hesapla | FitRehber',
        'seo_description': 'Ücretsiz kalori hesaplama aracı: yaş, boy, kilo ve aktivite '
                           'düzeyine göre günlük kalori ihtiyacını (TDEE), vücut yağ oranını, '
                           'vücut kitle indeksini (VKİ), ideal kiloyu, günlük su ihtiyacını ve '
                           'makro dağılımını saniyeler içinde hesapla. Basit ve detaylı '
                           '(US Navy) modlar.',
        'seo_structured_data': faq_page_json_ld(KALORI_SSS),
        'seo_breadcrumb': breadcrumb_json_ld([
            {'name': 'Ana Sayfa', 'url': '/'},
            {'name': 'Kalori Hesaplama', 'url': reverse('kalori_hesaplama')},
        ]),
        'sss': KALORI_SSS,
        'aktivite_secenekleri': kalori_hesaplayici.AKTIVITE_SECENEKLERI,
        'makro_oranlari': kalori_hesaplayici.MAKRO_ORANLARI,
        'sonuc': sonuc,
        'hata': hata,
    })


@require_POST
def kalori_hesapla(request):
    """JS fetch endpoint'i: sonucu render edilmis HTML parcasi olarak JSON içinde döner.

    Sonuç işaretlemesi tek yerde (partials/_kalori_sonuc.html) durur; hem bu endpoint
    hem de no-JS POST (kalori_hesaplama) aynı parçayı kullanır.
    """
    veri = request.POST.dict()
    mod = veri.pop('mod', 'basit')
    veri.pop('csrfmiddlewaretoken', None)
    try:
        sonuc = kalori_hesaplayici.hesapla(mod, **veri)
    except kalori_hesaplayici.GirdiHatasi as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    html = render_to_string('partials/_kalori_sonuc.html', {'sonuc': sonuc}, request=request)
    return JsonResponse({'html': html, 'tdee': sonuc['tdee']})


def robots_txt(request):
    disallowed_paths = [
        '/admin/',
        '/yonetim/',
        '/ckeditor-yukle/',
        '/aktivite-kaydet/',
        '/canli-arama/',
        '/dogrulama-gonder/',
        '/profil-foto/',
        '/sil/',
        '/duzenle/',
        '/begen/',
        '/kaydet/',
        '/yorum-sil/',
        '/cikis/',
    ]
    lines = ['User-agent: *']
    lines.extend(f'Disallow: {path}' for path in disallowed_paths)
    lines.extend(['', f'Sitemap: {absolute_url("/sitemap.xml")}', ''])
    return HttpResponse('\n'.join(lines), content_type='text/plain; charset=utf-8')


def google_site_verification(request):
    return HttpResponse(
        'google-site-verification: google4c81f11de67ce22.html',
        content_type='text/html; charset=utf-8',
    )


def _sitemap_entry(path, lastmod=None, changefreq='weekly', priority='0.5'):
    loc = xml_escape(absolute_url(path))
    parts = ['  <url>', f'    <loc>{loc}</loc>']
    if lastmod:
        parts.append(f'    <lastmod>{timezone.localtime(lastmod).date().isoformat()}</lastmod>')
    parts.extend([
        f'    <changefreq>{changefreq}</changefreq>',
        f'    <priority>{priority}</priority>',
        '  </url>',
    ])
    return '\n'.join(parts)


def sitemap_xml(request):
    latest_content_date = Icerik.published.aggregate(last=Max('tarih'))['last']
    entries = [
        _sitemap_entry(reverse('anasayfa'), latest_content_date, 'daily', '1.0'),
        _sitemap_entry(reverse('forum'), latest_content_date, 'daily', '0.8'),
        _sitemap_entry(reverse('kalori_hesaplama'), None, 'monthly', '0.8'),
        _sitemap_entry(reverse('kurallar'), None, 'monthly', '0.3'),
        _sitemap_entry(reverse('hakkimizda'), None, 'monthly', '0.3'),
        _sitemap_entry(reverse('iletisim'), None, 'monthly', '0.3'),
    ]

    # Profil sayfalari sitemap'te YOK: ince icerik (thin content) sinyali
    # vermemek icin yalnizca asil icerik URL'leri listelenir. Profiller ayrica
    # noindex isaretli.

    # Icerikler - optimize query
    for icerik in Icerik.published.filter(tur__in=['haber', 'soru']).only('id', 'slug', 'tur', 'tarih').order_by('-tarih').iterator(chunk_size=500):
        priority = '0.8' if icerik.tur == 'haber' else '0.6'
        entries.append(_sitemap_entry(icerik.get_absolute_url(), icerik.tarih, 'weekly', priority))

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{chr(10).join(entries)}\n"
        '</urlset>\n'
    )
    return HttpResponse(xml, content_type='application/xml; charset=utf-8')

# --- ADMIN MONITOR DASHBOARD ---
from .models import Aktivite, GunlukAktivite

def log_ihlali(request):
    """Güvenlik ihlalini veritabanına kaydeder."""
    from .models import GuvenlikIhlali
    ip = get_client_ip(request)
    GuvenlikIhlali.objects.create(
        user=request.user if request.user.is_authenticated else None,
        ip_adresi=ip,
        yol=request.get_full_path(),
        user_agent=request.META.get('HTTP_USER_AGENT', '')
    )



# --- CKEditor Resim Yükleme ---
@login_required
@require_POST
def ckeditor_resim_yukle(request):
    """CKEditor editöründen yüklenen resimleri karşılar. Sadece adminler kullanabilir."""
    if not request.user.is_superuser:
        return JsonResponse({'error': {'message': 'Yetkisiz erişim.'}}, status=403)
    
    upload = request.FILES.get('upload')
    if not upload:
        return JsonResponse({'error': {'message': 'Dosya bulunamadı.'}}, status=400)
    
    # Dosya boyutu kontrolü (max 5MB)
    if upload.size > 5 * 1024 * 1024:
        return JsonResponse({'error': {'message': 'Dosya boyutu en fazla 5MB olabilir.'}}, status=400)
    
    # Uzantı kontrolü
    allowed_extensions = ['jpg', 'jpeg', 'png', 'gif', 'webp']
    ext = upload.name.rsplit('.', 1)[-1].lower() if '.' in upload.name else ''
    if ext not in allowed_extensions:
        return JsonResponse({'error': {'message': f'Sadece şu dosya türleri kabul edilir: {", ".join(allowed_extensions)}'}}, status=400)
    
    # Gerçek resim doğrulaması
    try:
        from PIL import Image
        img = Image.open(upload)
        img.verify()
        upload.seek(0)
    except Exception:
        return JsonResponse({'error': {'message': 'Yüklenen dosya geçerli bir resim değil.'}}, status=400)
    
    from django.core.files.storage import default_storage

    try:
        optimized_upload = optimize_uploaded_image(upload, Path(upload.name).name)
        file_name = default_storage.save(f"ckeditor_resimleri/{optimized_upload.file.name}", optimized_upload.file)
        file_url = default_storage.url(file_name)
    except OSError:
        return JsonResponse({'error': {'message': 'Resim dosyasi kaydedilemedi. Dosya adini degistirip tekrar deneyin.'}}, status=500)
    
    return JsonResponse({'url': file_url})
@require_POST
def dogrulama_mail_gonder(request):
    """Kullanıcıya doğrulama e-postasını tekrar gönderir (Güvenli versiyon)."""
    email = request.POST.get('email', '').strip()
    if not email:
        return JsonResponse({'success': False, 'mesaj': 'E-posta adresi belirtilmedi.'}, status=400)

    # 1. Rate Limit Kontrolü (IP bazlı 5 dakikada 1)
    ip = get_client_ip(request)
    ip_limit_key = f"resend_limit_ip_{ip}"
    email_limit_key = f"resend_limit_email_{email.lower()}"
    if cache.get(ip_limit_key) or cache.get(email_limit_key):
        return JsonResponse({
            'success': False, 
            'mesaj': 'Çok sık deniyorsunuz. Lütfen birkaç dakika bekleyin.'
        }, status=429)

    generic_msg = 'Eğer bu e-posta adresi sistemimizde kayıtlıysa ve henüz doğrulanmamışsa, bir bağlantı gönderilecektir.'

    try:
        user = User.objects.filter(email__iexact=email).first()
        if user is None:
            raise User.DoesNotExist
        # Sadece pasif kullanıcılar için gönder
        if not user.is_active:
            email_address = EmailAddress.objects.filter(
                user=user, email__iexact=email,
            ).first()
            if email_address is None:
                raise EmailAddress.DoesNotExist
            email_address.send_confirmation(request, signup=False)
        cache.set(ip_limit_key, True, timeout=300)
        cache.set(email_limit_key, True, timeout=300)
        return JsonResponse({'success': True, 'mesaj': generic_msg})
    except (User.DoesNotExist, EmailAddress.DoesNotExist):
        # Güvenlik için enumerate engelle
        cache.set(ip_limit_key, True, timeout=300)
        cache.set(email_limit_key, True, timeout=300)
        return JsonResponse({'success': True, 'mesaj': generic_msg})
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"E-posta tekrar gönderim hatası: {e}")
        return JsonResponse({'success': False, 'mesaj': 'Bir hata oluştu.'}, status=500)
