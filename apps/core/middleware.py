"""
Small middleware classes used on every request:

* RequestConnectionMiddleware - one database connection shared by the whole request.
* SecurityHeadersMiddleware   - security headers added to every response.

The Content-Security-Policy matches the project rule "no inline styles and no inline scripts":
only files served from our own domain may run or style the page (plus Google Fonts for the font).
"""
from apps.core.db import begin_request, end_request

CSP = '; '.join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' https://fonts.googleapis.com",
    "font-src https://fonts.gstatic.com",
    "img-src 'self' data:",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])
PERMISSIONS_POLICY = 'camera=(), microphone=(), geolocation=(), payment=(), usb=()'


class RequestConnectionMiddleware:
    """
    Makes every db_cursor() call during one request share a single connection (see apps/core/db.py).

    It sits near the top of MIDDLEWARE so the current-user lookup, the views and the template
    context processors all use the same connection. The connection is opened only when
    something first asks for it and is always closed when the response is done, even on errors.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = begin_request()
        try:
            return self.get_response(request)
        finally:
            end_request(token)


class SecurityHeadersMiddleware:
    """Adds the headers Django does not set by itself. Never replaces one a view already set."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.headers.setdefault('Content-Security-Policy', CSP)
        response.headers.setdefault('Permissions-Policy', PERMISSIONS_POLICY)
        return response