"""AI asistan kullanım takibi: günlük kota, token sayacı ve yapılandırılmış log.

API, WEB projesinin şemasını paylaştığı için (tüm modeller ``managed=False``)
yeni tablo açmak yerine iki projenin ortak kullandığı veritabanı cache'ini
(``rate_limit_cache_table``) kullanır. Kalıcı analitik için ``api.ai_usage``
logger'ı her isteği tek satır JSON olarak yazar; log toplayıcıdan veya
cPanel log dosyasından analiz edilebilir.
"""

import json
import logging

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

usage_logger = logging.getLogger('api.ai_usage')

DEFAULT_DAILY_MESSAGE_LIMIT = 80
_DAY_SECONDS = 60 * 60 * 26  # gün sınırını rahat aşsın, ertesi gün düşsün


def daily_limit():
    value = getattr(settings, 'AI_DAILY_MESSAGE_LIMIT', DEFAULT_DAILY_MESSAGE_LIMIT)
    try:
        return max(int(value), 1)
    except (TypeError, ValueError):
        return DEFAULT_DAILY_MESSAGE_LIMIT


def _user_key(user):
    return getattr(user, 'pk', None) or getattr(user, 'id', None) or 'anon'


def _keys(user):
    day = timezone.localdate().isoformat()
    uid = _user_key(user)
    return f'ai:msg:{uid}:{day}', f'ai:tok:{uid}:{day}'


def _safe_get(key, default=0):
    try:
        return int(cache.get(key, default) or 0)
    except Exception:
        return default


def _safe_incr(key, amount):
    try:
        cache.add(key, 0, _DAY_SECONDS)
        return int(cache.incr(key, amount))
    except Exception:
        # Cache erişilemezse kota uygulamayı bırakırız; endpoint kırılmamalı.
        return 0


def quota_status(user):
    msg_key, _ = _keys(user)
    used = _safe_get(msg_key)
    limit = daily_limit()
    return {'used': used, 'limit': limit, 'remaining': max(limit - used, 0)}


def is_over_quota(user):
    status = quota_status(user)
    return status['used'] >= status['limit']


def record_usage(user, usage_tokens):
    """Başarılı bir AI yanıtından sonra mesaj ve token sayaçlarını artırır."""
    msg_key, tok_key = _keys(user)
    used = _safe_incr(msg_key, 1)
    _safe_incr(tok_key, int(usage_tokens or 0))
    limit = daily_limit()
    return {'used': used, 'limit': limit, 'remaining': max(limit - used, 0)}


def log_event(event, **fields):
    """Tek satır JSON log yazar (PII içermez: mesaj metni loglanmaz)."""
    payload = {'event': event, 'ts': timezone.now().isoformat()}
    payload.update(fields)
    try:
        usage_logger.info(json.dumps(payload, ensure_ascii=False, default=str))
    except Exception:
        pass


def record_feedback(user, rating):
    day = timezone.localdate().isoformat()
    key = f'ai:fb:{rating}:{day}'
    _safe_incr(key, 1)
    # Aynı mesaja tekrar tekrar oy verilmesini engellemek görünümün işidir.
    return _user_key(user)
