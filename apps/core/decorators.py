"""
View decorators (Decorator pattern): wrap a view to add a rule without
touching the view's own code.
"""
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.http import HttpResponseForbidden
from django.shortcuts import redirect
from django.utils.http import urlencode

from apps.core.ratelimit import RateLimiter, get_client_ip


def login_required_custom(view):
    """Send visitors who are not signed in to the login page, then back."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if request.current_user is None:
            messages.info(request, 'Please sign in to continue.')
            target = urlencode({'next': request.get_full_path()})
            return redirect(f"{_login_url()}?{target}")
        return view(request, *args, **kwargs)
    return wrapper


def admin_required(view):
    """Only administrators may open the page (others get 403)."""
    @wraps(view)
    @login_required_custom
    def wrapper(request, *args, **kwargs):
        if not request.current_user['is_admin']:
            return HttpResponseForbidden('Administrators only.')
        return view(request, *args, **kwargs)
    return wrapper


def rate_limited(max_attempts=None, window_seconds=None, scope='login', field='username'):
    """
    Attach `request.rate_limiter` (keyed on the POSTed `field` + client IP).
    The view decides when to call register_failure() / reset(); the decorator
    only builds the limiter. Defaults come from the LOGIN_* settings.
    """
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            identifier = request.POST.get(field, '').strip() if request.method == 'POST' else ''
            request.rate_limiter = RateLimiter(
                scope, identifier, get_client_ip(request),
                max_attempts or settings.LOGIN_MAX_ATTEMPTS,
                window_seconds or settings.LOGIN_WINDOW_SECONDS,
            )
            return view(request, *args, **kwargs)
        return wrapper
    return decorator


def _login_url():
    from django.urls import reverse
    return reverse('accounts:login')