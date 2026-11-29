"""
Email verification code for signup.

A signup is kept in the SESSION (not the database) until the emailed code is
confirmed, so unverified people never create rows. The code itself is never
stored: only a keyed hash of it (salted_hmac uses SECRET_KEY).
"""
import secrets
import time

from django.conf import settings
from django.utils.crypto import constant_time_compare, salted_hmac

from apps.core.components import OTP_LENGTH, OTP_MAX_ATTEMPTS, SESSION_SIGNUP_KEY


def generate_code():
    return f'{secrets.randbelow(10 ** OTP_LENGTH):0{OTP_LENGTH}d}'


def _hash(code, email):
    return salted_hmac('cityconnect.signup-otp', f'{email.lower()}|{code}').hexdigest()


def start(request, signup_data, code):
    """Remember the signup (password already hashed) together with the code's hash."""
    now = time.time()
    request.session[SESSION_SIGNUP_KEY] = {
        **signup_data,
        'otp_hash': _hash(code, signup_data['email']),
        'expires': now + settings.OTP_EXPIRY_MINUTES * 60,
        'sent_at': now,
        'attempts': 0,
    }


def renew(request, code):
    """Replace the code (resend). Keeps the signup data."""
    pending = get_pending(request)
    now = time.time()
    pending.update(otp_hash=_hash(code, pending['email']), expires=now + settings.OTP_EXPIRY_MINUTES * 60,
                   sent_at=now, attempts=0)
    request.session[SESSION_SIGNUP_KEY] = pending


def get_pending(request):
    return request.session.get(SESSION_SIGNUP_KEY)


def clear(request):
    request.session.pop(SESSION_SIGNUP_KEY, None)


def resend_wait_seconds(pending):
    ready_at = pending['sent_at'] + settings.OTP_RESEND_COOLDOWN_MINUTES * 60
    return max(0, int(ready_at - time.time()) + 1) if ready_at > time.time() else 0


def check(request, code):
    """Returns 'ok', 'wrong', 'expired' or 'locked' (too many wrong codes)."""
    pending = get_pending(request)
    if time.time() > pending['expires']:
        return 'expired'
    if constant_time_compare(_hash(code, pending['email']), pending['otp_hash']):
        return 'ok'
    pending['attempts'] += 1
    request.session[SESSION_SIGNUP_KEY] = pending
    return 'locked' if pending['attempts'] >= OTP_MAX_ATTEMPTS else 'wrong'