import base64
import datetime
import hashlib
import hmac

from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.views import TokenRefreshView

from .models import MobileOAuthCode
from .profile_utils import ensure_user_profile

MOBILE_OAUTH_CODE_TTL = datetime.timedelta(minutes=5)


class TokenRefreshSerializerWithExpiry(TokenRefreshSerializer):
    """Refresh yanitina kalan omur bilgisini ekler.

    Istemci, yeni access token'i aldiktan sonra bir sonraki proaktif
    yenilemeyi zamanlayabilsin diye `expires_in` (saniye) dondurulur.
    """

    def validate(self, attrs):
        data = super().validate(attrs)
        access = data.get('access')
        if access:
            try:
                token = AccessToken(access)
                data['expires_in'] = int(
                    token['exp'] - timezone.now().timestamp()
                )
            except Exception:
                # Sure hesaplanamazsa alan eklenmez; istemci eski davranisa
                # (401'e dusup yenileme) devam eder.
                pass
        return data


class TokenRefreshThrottleView(TokenRefreshView):
    """Refresh token ile yeni access token alan uc nokta — throttle'lu.

    SimpleJWT'nin hazir `TokenRefreshView`'i sinif duzeyinde throttle tanimlamaz.
    Refresh token'i ele gecirilmis bir istemci, limitsizce token yenileyerek
    hem kaba kuvvet hem de veri tabani amplifikasyonu yapabilirdi. Burada
    `auth_refresh` kapsami ile dakikalik bir limit uygulanir.
    """

    throttle_scope = 'auth_refresh'
    serializer_class = TokenRefreshSerializerWithExpiry


class AuthLoginThrottle(AnonRateThrottle):
    """Sifre brute-force korumasi — IP basina dakikalik deneme limiti.

    Oran settings.REST_FRAMEWORK DEFAULT_THROTTLE_RATES['auth_login'] ile
    yonetilir. Basarili giris yapan kullanicilari etkilemez; yalniz ayni
    IP'den gelen yogun anonim denemeleri keser."""
    scope = 'auth_login'


class AuthOAuthThrottle(AnonRateThrottle):
    """Mobil Google OAuth kod degisimi icin IP bazli limit."""
    scope = 'auth_oauth'


def _code_challenge_for_verifier(code_verifier):
    digest = hashlib.sha256(code_verifier.encode('utf-8')).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b'=').decode('ascii')


def _token_expires_in(token) -> int | None:
    """Access token'in kalan ömrü (saniye).

    Token beklenmedik bir tipteyse veya `exp` claim'i yoksa None döner;
    istemci o durumda eski davranışa (401'e düşünce yenileme) devam eder.
    """
    try:
        exp = token['exp']
    except (TypeError, KeyError, IndexError):
        return None
    try:
        return int(exp - timezone.now().timestamp())
    except (TypeError, ValueError):
        return None


def _auth_payload(user, profile):
    refresh = RefreshToken.for_user(user)
    access_token = refresh.access_token
    payload = {
        'access': str(access_token),
        'refresh': str(refresh),
        'kullanici': {
            'id': user.id,
            'username': user.username,
            'email': user.email,
            # Ad/Soyad: Google ile giris yapan kullanicida allauth bu alanlari
            # Google hesabindan doldurur; mobil onboarding ekrani bunlari
            # varsayilan deger olarak gosterir.
            'first_name': user.first_name,
            'last_name': user.last_name,
            'is_staff': user.is_staff,
            'is_superuser': user.is_superuser,
            'is_onboarded': profile.is_onboarded,
        },
    }

    # Access token'in kalan omru (saniye). Istemci tokeni PROAKTIF olarak
    # yenileyebilsin diye gonderiliyor: once her uygulama acilisinda
    # 401 -> yenile -> tekrar turu atilirdi.
    expires_in = _token_expires_in(access_token)
    if expires_in is not None:
        payload['expires_in'] = expires_in

    return payload


def _oauth_error(message, code, response_status=status.HTTP_400_BAD_REQUEST):
    return Response(
        {'hata': message, 'code': code},
        status=response_status,
    )


def _request_string(data, key):
    value = data.get(key)
    if not isinstance(value, str):
        return ''
    return value.strip()


def _safe_compare(left, right):
    try:
        return hmac.compare_digest(left, right)
    except TypeError:
        return False


def _inactive_user_for_credentials(username, password):
    try:
        user = User.objects.get(username=username)
    except User.DoesNotExist:
        return None

    if getattr(user, 'is_active', True):
        return None

    if not user.check_password(password):
        return None

    return user


@api_view(['POST'])
@permission_classes([AllowAny])
def register(request):
    site_base_url = getattr(settings, 'PUBLIC_SITE_BASE_URL', 'https://fitrehber.com.tr')
    return Response(
        {
            'hata': 'Mobil kayıt işlemi e-posta doğrulaması için WEB servisine taşındı.',
            'code': 'registration_moved',
            'register_url': f'{site_base_url.rstrip("/")}/mobile/auth/register/',
        },
        status=426,
    )


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([AuthLoginThrottle])
def login(request):
    username = request.data.get('username')
    password = request.data.get('password')

    if not username or not password:
        return Response(
            {'hata': 'Kullanıcı adı ve şifre zorunludur.'},
            status=status.HTTP_400_BAD_REQUEST
        )

    user = authenticate(username=username, password=password)

    if not user:
        inactive_user = _inactive_user_for_credentials(username, password)
        if inactive_user:
            return Response(
                {
                    'hata': 'E-posta adresinizi doğrulamanız gerekiyor.',
                    'code': 'email_verification_required',
                    'email': inactive_user.email,
                },
                status=status.HTTP_403_FORBIDDEN
            )

        return Response(
            {'hata': 'Kullanıcı adı veya şifre hatalı.'},
            status=status.HTTP_401_UNAUTHORIZED
        )

    if not getattr(user, 'is_active', True):
        return Response(
            {
                'hata': 'E-posta adresinizi doğrulamanız gerekiyor.',
                'code': 'email_verification_required',
                'email': user.email,
            },
            status=status.HTTP_403_FORBIDDEN
        )

    profile = ensure_user_profile(user)

    # Ban kontrolu — banli veya susturulmus kullanici JWT token alamasin.
    # API katmanindaki IsActiveUser permission'i sonraki isteklerde yakaliyor
    # zaten ama login'de token uretmemek daha temiz: kullanici banlandigini
    # uygulama acilirken degil, giris denemesinde gorur.
    if getattr(profile, 'is_banned', False):
        return Response(
            {'hata': 'Hesabin yoneticiler tarafindan engellendi.', 'code': 'banned'},
            status=status.HTTP_403_FORBIDDEN,
        )
    timeout_until = getattr(profile, 'timeout_until', None)
    if timeout_until and timeout_until > timezone.now():
        return Response(
            {
                'hata': 'Hesabin gecici olarak susturuldu.',
                'code': 'timed_out',
                'timeout_until': timeout_until.isoformat(),
            },
            status=status.HTTP_403_FORBIDDEN,
        )

    return Response(_auth_payload(user, profile))


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([AuthOAuthThrottle])
def google_token_exchange(request):
    code_str = _request_string(request.data, 'code')
    state = _request_string(request.data, 'state')
    code_verifier = _request_string(request.data, 'code_verifier')

    if not code_str or not state or not code_verifier:
        return _oauth_error(
            'Kod, state ve code_verifier parametreleri zorunludur.',
            'invalid_request',
        )

    try:
        with transaction.atomic():
            try:
                oauth_code = (
                    MobileOAuthCode.objects
                    .select_for_update()
                    .select_related('user')
                    .get(code=code_str)
                )
            except MobileOAuthCode.DoesNotExist:
                return _oauth_error(
                    'Geçersiz veya daha önce kullanılmış Google giriş kodu.',
                    'invalid_code',
                )

            if timezone.now() - oauth_code.created_at > MOBILE_OAUTH_CODE_TTL:
                oauth_code.delete()
                return _oauth_error(
                    'Google giriş kodunun süresi dolmuş.',
                    'expired_code',
                )

            if not _safe_compare(oauth_code.state, state):
                return _oauth_error(
                    'Google giriş state doğrulaması başarısız.',
                    'invalid_state',
                )

            expected_challenge = _code_challenge_for_verifier(code_verifier)
            if not _safe_compare(oauth_code.code_challenge, expected_challenge):
                return _oauth_error(
                    'Google giriş doğrulaması başarısız.',
                    'invalid_verifier',
                )

            user = oauth_code.user
            profile = ensure_user_profile(user)

            if getattr(profile, 'is_banned', False):
                oauth_code.delete()
                return _oauth_error(
                    'Hesabin yoneticiler tarafindan engellendi.',
                    'banned',
                    status.HTTP_403_FORBIDDEN,
                )

            timeout_until = getattr(profile, 'timeout_until', None)
            if timeout_until and timeout_until > timezone.now():
                oauth_code.delete()
                return Response(
                    {
                        'hata': 'Hesabin gecici olarak susturuldu.',
                        'code': 'timed_out',
                        'timeout_until': timeout_until.isoformat(),
                    },
                    status=status.HTTP_403_FORBIDDEN,
                )

            oauth_code.delete()
    except UnicodeEncodeError:
        return _oauth_error(
            'Google giriş doğrulaması başarısız.',
            'invalid_verifier',
        )

    return Response(_auth_payload(user, profile))
