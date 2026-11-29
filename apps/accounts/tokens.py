"""
Password-reset links.

The link carries a signed, time-limited token (django.core.signing), not a
database row. It holds the user id and a fingerprint of the CURRENT password
hash, so once the password changes the same link stops working: single use.
"""
from django.conf import settings
from django.core import signing

from apps.accounts import repository

SALT = 'cityconnect.password-reset'


def make_token(user):
    return signing.dumps({'u': user['userid'], 'f': user['pw_fp']}, salt=SALT)


def read_token(token):
    """Return the user row if the token is genuine, fresh and unused, otherwise None."""
    try:
        payload = signing.loads(token, salt=SALT, max_age=settings.PASSWORD_RESET_TIMEOUT)
        user = repository.get_user_for_reset(int(payload['u']))
    except (signing.BadSignature, KeyError, TypeError, ValueError):
        return None
    if user is None or user['pw_fp'] != payload['f']:
        return None
    return user