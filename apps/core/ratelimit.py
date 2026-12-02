"""
Login rate limiting, stored in Django's database cache so it works across
serverless instances.

One RateLimiter tracks one (scope, identifier, ip) combination, e.g. the
username "ria" trying to sign in from IP 1.2.3.4. The cached value is
(failure_count, expires_at_timestamp).
"""
import hashlib
import time

from django.conf import settings
from django.core.cache import cache


def get_client_ip(request):
    """
    Real client IP. X-Forwarded-For is trusted ONLY when the project is set up
    behind a proxy (SECURE_PROXY_SSL_HEADER, i.e. DEBUG=False on Vercel);
    otherwise anyone could fake it to dodge the limit.
    """
    if getattr(settings, 'SECURE_PROXY_SSL_HEADER', None):
        forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
        if forwarded:
            return forwarded.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR', '') or 'unknown'


class RateLimiter:
    def __init__(self, scope, identifier, ip, max_attempts, window_seconds):
        raw = f'{scope}|{identifier.lower()}|{ip}'
        self.key = 'rl:' + hashlib.sha256(raw.encode()).hexdigest()
        self.max_attempts = max_attempts
        self.window = window_seconds

    def _state(self):
        value = cache.get(self.key)
        if not value:
            return 0, 0
        count, expires = value
        if expires <= time.time():
            return 0, 0
        return count, expires

    def is_locked(self):
        return self._state()[0] >= self.max_attempts

    def seconds_left(self):
        count, expires = self._state()
        return max(0, int(expires - time.time())) if count >= self.max_attempts else 0

    def register_failure(self):
        count, _ = self._state()
        cache.set(self.key, (count + 1, time.time() + self.window), timeout=self.window)

    def reset(self):
        cache.delete(self.key)

    def lock_message(self):
        minutes = max(1, -(-self.seconds_left() // 60))
        unit = 'minute' if minutes == 1 else 'minutes'
        return f'Too many failed attempts. Please try again in {minutes} {unit}.'


def hit_fixed_window(scope, identifier, max_hits, window_seconds):
    """
    Count one action in the current time slot. Returns False when the person has
    already used up max_hits in this slot (slots are window_seconds long).
    Used for sending mail and group posts, where a steady talker must not be locked out for good.
    """
    slot = int(time.time() // window_seconds)
    key = 'fw:' + hashlib.sha256(f'{scope}|{identifier}|{slot}'.encode()).hexdigest()
    cache.add(key, 0, timeout=window_seconds + 1)
    try:
        return cache.incr(key) <= max_hits
    except ValueError:  # the slot expired between add() and incr()
        cache.set(key, 1, timeout=window_seconds + 1)
        return True