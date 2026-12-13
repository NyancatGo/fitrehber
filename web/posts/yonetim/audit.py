from django.contrib.auth import get_user_model

from core.security_utils import get_client_ip
from posts.models import AdminActionLog


User = get_user_model()


def target_identity(target):
    if target is None:
        return '', '', ''
    meta = getattr(target, '_meta', None)
    target_model = meta.label if meta else target.__class__.__name__
    target_id = str(getattr(target, 'pk', '') or '')
    target_label = str(target)[:255]
    return target_model, target_id, target_label


def log_admin_action(request, action, *, target=None, metadata=None):
    actor = getattr(request, 'user', None)
    if not getattr(actor, 'is_authenticated', False):
        actor = None

    target_model, target_id, target_label = target_identity(target)
    return AdminActionLog.objects.create(
        actor=actor,
        action=action,
        target_model=target_model,
        target_id=target_id,
        target_label=target_label,
        metadata=metadata or {},
        ip_adresi=get_client_ip(request),
        user_agent=request.META.get('HTTP_USER_AGENT', '')[:2000],
    )
