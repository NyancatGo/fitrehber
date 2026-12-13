from functools import wraps

from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.utils import timezone

from core.security_utils import get_client_ip
from posts.models import GuvenlikIhlali


ACCESS = 'posts.access_yonetim_v2'
MANAGE_USERS = 'posts.manage_yonetim_users'
MODERATE_CONTENT = 'posts.moderate_yonetim_content'
MANAGE_TAXONOMY = 'posts.manage_yonetim_taxonomy'
MANAGE_SECURITY = 'posts.manage_yonetim_security'
EXPORT_DATA = 'posts.export_yonetim_data'
MANAGE_FOODS = 'posts.manage_yonetim_foods'
HARD_DELETE = 'posts.hard_delete_yonetim_records'

ROLE_DEFINITIONS = {
    'Yonetim Admin': [
        ACCESS,
        MANAGE_USERS,
        MODERATE_CONTENT,
        MANAGE_TAXONOMY,
        MANAGE_SECURITY,
        EXPORT_DATA,
        MANAGE_FOODS,
        HARD_DELETE,
    ],
    'Moderator': [ACCESS, MANAGE_USERS, MODERATE_CONTENT, MANAGE_SECURITY],
    'Editor': [ACCESS, MODERATE_CONTENT, MANAGE_TAXONOMY, MANAGE_FOODS],
    'Support': [ACCESS, MANAGE_USERS, EXPORT_DATA],
}


def has_yonetim_perm(user, permission=None):
    if not getattr(user, 'is_authenticated', False) or not user.is_active:
        return False
    if user.is_superuser:
        return True
    if not user.has_perm(ACCESS):
        return False
    if permission is None:
        return True
    return user.has_perm(permission)


def log_unauthorized_access(request):
    GuvenlikIhlali.objects.create(
        user=request.user if getattr(request.user, 'is_authenticated', False) else None,
        ip_adresi=get_client_ip(request),
        yol=request.get_full_path(),
        user_agent=request.META.get('HTTP_USER_AGENT', ''),
    )


def yonetim_required(permission=None):
    def decorator(view_func):
        @login_required(login_url='/giris/')
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if has_yonetim_perm(request.user, permission):
                return view_func(request, *args, **kwargs)
            log_unauthorized_access(request)
            return render(request, 'yetkisiz_erisim.html', {'now': timezone.now()}, status=403)

        return wrapper

    return decorator
