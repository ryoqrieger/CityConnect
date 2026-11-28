"""Sign-in helpers: password check, session login/logout, safe redirects."""
from django.contrib.auth.hashers import check_password, make_password
from django.utils.http import url_has_allowed_host_and_scheme

from apps.accounts import repository
from apps.core.components import SESSION_FINGERPRINT_KEY, SESSION_USER_KEY

# A real hash used to burn the same time when the username does not exist,
# so response time does not reveal which usernames are registered.
_DUMMY_HASH = make_password('not-a-real-password')


def check_credentials(username, password):
    """Return the user row if the password is right, otherwise None."""
    user = repository.get_user_for_login(username)
    if user is None:
        check_password(password, _DUMMY_HASH)
        return None
    return user if check_password(password, user['password']) else None


def log_in(request, user):
    request.session.flush()  # new session key: prevents session fixation
    request.session[SESSION_USER_KEY] = user['userid']
    request.session[SESSION_FINGERPRINT_KEY] = user['pw_fp']


def log_out(request):
    request.session.flush()


def safe_next_url(request, fallback):
    """Honour ?next= only when it points to this same site."""
    target = request.POST.get('next') or request.GET.get('next') or ''
    if target and url_has_allowed_host_and_scheme(
            target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return target
    return fallback