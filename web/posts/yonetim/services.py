from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.utils import timezone

from posts.models import Profil, YAYIN_DURUMU_SECENEKLERI

from .audit import log_admin_action


VALID_STATUSES = {key for key, _label in YAYIN_DURUMU_SECENEKLERI}


def _guard_user_action(actor, target_user):
    if target_user.is_superuser:
        raise ValidationError('Superuser hesaplar V2 aksiyonlariyla degistirilemez.')
    if actor.pk == target_user.pk:
        raise ValidationError('Kendi hesabinizda bu aksiyonu uygulayamazsiniz.')


def set_user_ban(request, target_user):
    _guard_user_action(request.user, target_user)
    profil, _created = Profil.objects.get_or_create(user=target_user)
    profil.is_banned = not profil.is_banned
    profil.save(update_fields=['is_banned'])
    log_admin_action(
        request,
        'user_ban_toggle',
        target=target_user,
        metadata={'is_banned': profil.is_banned},
    )
    return profil.is_banned


def set_user_timeout(request, target_user, duration):
    _guard_user_action(request.user, target_user)
    profil, _created = Profil.objects.get_or_create(user=target_user)
    if duration == 'remove':
        profil.timeout_until = None
        action = 'user_timeout_clear'
        metadata = {'timeout_until': None}
    else:
        try:
            days = int(duration)
        except (TypeError, ValueError):
            raise ValidationError('Gecersiz susturma suresi.')
        if days not in {1, 3, 7, 30}:
            raise ValidationError('Gecersiz susturma suresi.')
        profil.timeout_until = timezone.now() + timedelta(days=days)
        action = 'user_timeout_set'
        metadata = {'days': days, 'timeout_until': profil.timeout_until.isoformat()}
    profil.save(update_fields=['timeout_until'])
    log_admin_action(request, action, target=target_user, metadata=metadata)
    return profil.timeout_until


def set_user_active(request, target_user, active):
    _guard_user_action(request.user, target_user)
    target_user.is_active = active
    target_user.save(update_fields=['is_active'])
    log_admin_action(
        request,
        'user_reactivate' if active else 'user_deactivate',
        target=target_user,
        metadata={'is_active': active},
    )


def set_content_status(request, content, durum, note=''):
    if durum not in VALID_STATUSES:
        raise ValidationError('Gecersiz icerik durumu.')
    old_status = content.durum
    content.durum = durum
    content.moderasyon_notu = note or ''
    content.durum_guncelleyen = request.user
    content.durum_guncelleme_tarihi = timezone.now()
    content.save(update_fields=['durum', 'moderasyon_notu', 'durum_guncelleyen', 'durum_guncelleme_tarihi'])
    log_admin_action(
        request,
        'content_status',
        target=content,
        metadata={'old_status': old_status, 'new_status': durum, 'note': note or ''},
    )


def set_comment_status(request, comment, durum, note=''):
    if durum not in VALID_STATUSES:
        raise ValidationError('Gecersiz yorum durumu.')
    old_status = comment.durum
    comment.durum = durum
    comment.moderasyon_notu = note or ''
    comment.durum_guncelleyen = request.user
    comment.durum_guncelleme_tarihi = timezone.now()
    comment.save(update_fields=['durum', 'moderasyon_notu', 'durum_guncelleyen', 'durum_guncelleme_tarihi'])
    log_admin_action(
        request,
        'comment_status',
        target=comment,
        metadata={'old_status': old_status, 'new_status': durum, 'note': note or ''},
    )


def manual_ban_cache_key(ip_address):
    prefix = getattr(settings, 'RATELIMIT_CACHE_PREFIX', 'rate_limit_v2')
    return f'{prefix}:manual_ban:{str(ip_address).strip(":")}'


def invalidate_manual_ban_cache(ip_address):
    cache.delete(manual_ban_cache_key(ip_address))


def log_ip_ban_change(request, banned_ip, action='security_change'):
    invalidate_manual_ban_cache(banned_ip.ip_address)
    log_admin_action(
        request,
        action,
        target=banned_ip,
        metadata={'ip_address': banned_ip.ip_address, 'reason': banned_ip.reason or ''},
    )


def delete_user(request, target_user):
    _guard_user_action(request.user, target_user)
    username = target_user.username
    log_admin_action(
        request,
        'hard_delete',
        target=target_user,
        metadata={'username': username, 'deleted_by': request.user.username},
    )
    target_user.delete()
    return username
