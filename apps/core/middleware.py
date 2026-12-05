"""
Security headers added to every response.

The Content-Security-Policy matches the project rule "no inline styles and no inline scripts":
only files served from our own domain may run or style the page (plus Google Fonts for the font).
"""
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


class SecurityHeadersMiddleware:
    """Adds the headers Django does not set by itself. Never replaces one a view already set."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.headers.setdefault('Content-Security-Policy', CSP)
        response.headers.setdefault('Permissions-Policy', PERMISSIONS_POLICY)
        return response