from django.core.exceptions import ObjectDoesNotExist
from django.utils import timezone
from rest_framework import permissions
from rest_framework.exceptions import PermissionDenied


def _get_profile(user):
    """Auth edilmis user'in profilini guvenli sekilde dondur. Profil yoksa None."""
    if not getattr(user, 'is_authenticated', False):
        return None
    try:
        return user.profil
    except (AttributeError, ObjectDoesNotExist):
        return None


class IsActiveUser(permissions.BasePermission):
    """Kullanici 'is_banned' veya aktif 'timeout_until' degeri varsa tum
    authenticated isteklerini engeller.

    Anonim (auth edilmemis) istekler bu kontrole tabi degildir; ayri bir
    IsAuthenticated permission'i ile zincirlenmeli. Bu sinif yalniz banli
    veya susturulmus user'lari yakalamak icindir."""

    BAN_MESSAGE = {
        'code': 'banned',
        'detail': 'Hesabin yoneticiler tarafindan engellendi.',
    }

    TIMEOUT_MESSAGE = 'Hesabin gecici olarak susturuldu. Lutfen daha sonra tekrar dene.'

    def has_permission(self, request, view):
        user = getattr(request, 'user', None)
        if not getattr(user, 'is_authenticated', False):
            return True

        profile = _get_profile(user)
        if profile is None:
            return True

        # Kalici ban — WEB ProfilModel.is_banned BooleanField, API mirror'da
        # IntegerField olarak tutulur (0/1). Truthy degerleri yakala.
        if getattr(profile, 'is_banned', False):
            raise PermissionDenied(self.BAN_MESSAGE)

        # Gecici susturma — gelecek tarihli timeout_until varsa engelle.
        timeout_until = getattr(profile, 'timeout_until', None)
        if timeout_until and timeout_until > timezone.now():
            raise PermissionDenied({
                'code': 'timed_out',
                'detail': self.TIMEOUT_MESSAGE,
                'timeout_until': timeout_until.isoformat(),
            })

        return True


class IsOnboardedUser(permissions.BasePermission):
    def has_permission(self, request, view):
        user = getattr(request, 'user', None)
        if not getattr(user, 'is_authenticated', False):
            return True

        profile = _get_profile(user)
        is_onboarded = bool(getattr(profile, 'is_onboarded', False)) if profile else False

        if is_onboarded:
            return True

        raise PermissionDenied(
            {
                'code': 'onboarding_required',
                'detail': 'Devam etmek için profil kurulumunu tamamlamalısın.',
            }
        )
