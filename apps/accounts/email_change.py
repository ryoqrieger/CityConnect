"""
Changing the email address.

The new address must prove it is real by entering a code sent THERE. Until then the old address
stays the account's email, so a typo can never lock anybody out.

One waiting request per person lives in the `email_change` table (not in the session), keyed by the
person, so it works on any device. Like the signup code, the code itself is never stored (only a keyed
hash), and the count of wrong guesses is kept in the shared rate-limit table under a key made from that
hash: a new code gets a fresh counter, and nobody can reset it by replaying anything.
"""
import secrets

from django.conf import settings
from django.utils.crypto import constant_time_compare, salted_hmac
from psycopg2 import errors as pg_errors

from apps.core.components import OTP_LENGTH, OTP_MAX_ATTEMPTS
from apps.core.db import db_cursor
from apps.core.ratelimit import RateLimiter


def generate_code():
    return f'{secrets.randbelow(10 ** OTP_LENGTH):0{OTP_LENGTH}d}'


def _hash(code, user_id, email):
    return salted_hmac('cityconnect.email-change-otp', f'{user_id}|{email.lower()}|{code}').hexdigest()


def mask_email(email):
    """ria.k@example.com -> r***@example.com (what is shown to the OLD address and in notices)."""
    name, _, domain = email.partition('@')
    return f'{name[:1]}***@{domain}'


def start(user_id, new_email, code):
    """Save (or replace) this person's waiting request."""
    with db_cursor(commit=True) as cur:
        cur.execute("""INSERT INTO email_change (userid, new_email, code_hash, expires_at, sent_at)
                       VALUES (%(u)s, %(email)s, %(hash)s, clock_timestamp() + make_interval(mins => %(mins)s),
                               clock_timestamp())
                       ON CONFLICT (userid) DO UPDATE
                       SET new_email = EXCLUDED.new_email, code_hash = EXCLUDED.code_hash,
                           expires_at = EXCLUDED.expires_at, sent_at = EXCLUDED.sent_at""",
                    {'u': user_id, 'email': new_email, 'hash': _hash(code, user_id, new_email),
                     'mins': settings.OTP_EXPIRY_MINUTES})


def renew(user_id, code):
    """A fresh code for the same new address (resend). False when there is no waiting request."""
    pending = get_pending(user_id)
    if pending is None:
        return False
    with db_cursor(commit=True) as cur:
        cur.execute("""UPDATE email_change
                       SET code_hash = %(hash)s, sent_at = clock_timestamp(),
                           expires_at = clock_timestamp() + make_interval(mins => %(mins)s)
                       WHERE userid = %(u)s""",
                    {'u': user_id, 'hash': _hash(code, user_id, pending['new_email']),
                     'mins': settings.OTP_EXPIRY_MINUTES})
    return True


def get_pending(user_id):
    """The waiting request with `expired` and `wait_seconds` (until a new code may be asked for), or None."""
    with db_cursor() as cur:
        cur.execute("""SELECT new_email, code_hash,
                              expires_at <= clock_timestamp() AS expired,
                              GREATEST(0, CEIL(EXTRACT(EPOCH FROM (
                                  sent_at + make_interval(mins => %(cool)s) - clock_timestamp()))))::int AS wait_seconds
                       FROM email_change WHERE userid = %(u)s""",
                    {'u': user_id, 'cool': settings.OTP_RESEND_COOLDOWN_MINUTES})
        return cur.fetchone()


def clear(user_id):
    with db_cursor(commit=True) as cur:
        cur.execute('DELETE FROM email_change WHERE userid = %s', (user_id,))


def _wrong_guesses(pending):
    return RateLimiter('email_change_code', pending['code_hash'], '-', OTP_MAX_ATTEMPTS,
                       settings.OTP_EXPIRY_MINUTES * 60)


def check(user_id, pending, code):
    """Returns 'ok', 'wrong', 'expired' or 'locked' (too many wrong codes)."""
    if pending['expired']:
        return 'expired'
    guesses = _wrong_guesses(pending)
    if guesses.is_locked():
        return 'locked'
    if constant_time_compare(_hash(code, user_id, pending['new_email']), pending['code_hash']):
        guesses.reset()
        return 'ok'
    guesses.register_failure()
    return 'locked' if guesses.is_locked() else 'wrong'


def apply(user_id, new_email):
    """
    The code was right: switch the address and drop the waiting request, in one transaction.
    Returns the OLD address, or None when someone else took the new address in the meantime.
    """
    try:
        with db_cursor(commit=True) as cur:
            cur.execute('SELECT email FROM users WHERE userid = %s FOR UPDATE', (user_id,))
            old = cur.fetchone()['email']
            cur.execute('UPDATE users SET email = %s WHERE userid = %s', (new_email, user_id))
            cur.execute('DELETE FROM email_change WHERE userid = %s', (user_id,))
            return old
    except pg_errors.UniqueViolation:
        clear(user_id)
        return None