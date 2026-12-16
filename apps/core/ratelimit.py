"""
Rate limiting, stored in the `rate_limit` table so it works across serverless instances.

It uses db_cursor(), so inside a web request it shares the request's one database
connection, and every count is a single SQL statement (an "upsert"), which is also safe
when two requests arrive at the same moment.

Two tools:

* RateLimiter       - counts FAILURES (wrong password, wrong code) and locks after N of them.
                      One RateLimiter tracks one (scope, identifier, ip) combination, e.g. the
                      username "ria" trying to sign in from IP 1.2.3.4. The lock runs out
                      `window_seconds` after the LAST failure.
* hit_fixed_window  - counts ACTIONS (sending mail, posting) and refuses the ones over the limit
                      inside a window that starts at the first action.

A row looks like: (limit_key, hits, expires_at). Finished rows are deleted now and then.
"""
import hashlib
import random

from django.conf import settings

from apps.core.components import RATE_LIMIT_CLEANUP_ONE_IN
from apps.core.db import db_cursor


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


def _key(prefix, raw):
    return prefix + hashlib.sha256(raw.encode()).hexdigest()


def _delete_finished_rows(cur):
    """Housekeeping: about one write in RATE_LIMIT_CLEANUP_ONE_IN also removes old finished rows."""
    if random.randrange(RATE_LIMIT_CLEANUP_ONE_IN) == 0:
        cur.execute("DELETE FROM rate_limit WHERE expires_at < clock_timestamp() - INTERVAL '1 hour'")


class RateLimiter:
    def __init__(self, scope, identifier, ip, max_attempts, window_seconds):
        self.key = _key('rl:', f'{scope}|{identifier.lower()}|{ip}')
        self.max_attempts = max_attempts
        self.window = window_seconds

    def _state(self):
        """(failures, seconds until the lock runs out). (0, 0) when there is no live row."""
        with db_cursor() as cur:
            cur.execute(
                """SELECT hits, EXTRACT(EPOCH FROM (expires_at - clock_timestamp())) AS seconds_left
                   FROM rate_limit WHERE limit_key = %s""",
                (self.key,),
            )
            row = cur.fetchone()
        if not row or row['seconds_left'] <= 0:
            return 0, 0
        return row['hits'], float(row['seconds_left'])

    def is_locked(self):
        return self._state()[0] >= self.max_attempts

    def seconds_left(self):
        count, seconds = self._state()
        return max(0, int(seconds)) if count >= self.max_attempts else 0

    def register_failure(self):
        with db_cursor(commit=True) as cur:
            cur.execute(
                """INSERT INTO rate_limit AS r (limit_key, hits, expires_at)
                   VALUES (%(key)s, 1, clock_timestamp() + make_interval(secs => %(window)s))
                   ON CONFLICT (limit_key) DO UPDATE
                   SET hits = CASE WHEN r.expires_at <= clock_timestamp() THEN 1 ELSE r.hits + 1 END,
                       expires_at = EXCLUDED.expires_at""",
                {'key': self.key, 'window': self.window},
            )
            _delete_finished_rows(cur)

    def reset(self):
        with db_cursor(commit=True) as cur:
            cur.execute('DELETE FROM rate_limit WHERE limit_key = %s', (self.key,))

    def lock_message(self):
        minutes = max(1, -(-self.seconds_left() // 60))
        unit = 'minute' if minutes == 1 else 'minutes'
        return f'Too many failed attempts. Please try again in {minutes} {unit}.'


def hit_fixed_window(scope, identifier, max_hits, window_seconds):
    """
    Count one action. Returns False when the person has already used up max_hits since their
    window started (a window starts at the first action and lasts window_seconds).
    Used for sending mail and group posts, where a steady talker must not be locked out for good.
    """
    with db_cursor(commit=True) as cur:
        cur.execute(
            """INSERT INTO rate_limit AS r (limit_key, hits, expires_at)
               VALUES (%(key)s, 1, clock_timestamp() + make_interval(secs => %(window)s))
               ON CONFLICT (limit_key) DO UPDATE
               SET hits = CASE WHEN r.expires_at <= clock_timestamp() THEN 1 ELSE r.hits + 1 END,
                   expires_at = CASE WHEN r.expires_at <= clock_timestamp()
                                     THEN EXCLUDED.expires_at ELSE r.expires_at END
               RETURNING hits""",
            {'key': _key('fw:', f'{scope}|{identifier}'), 'window': window_seconds},
        )
        hits = cur.fetchone()['hits']
        _delete_finished_rows(cur)
    return hits <= max_hits