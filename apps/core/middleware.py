"""
Small middleware classes used on every request:

* RequestConnectionMiddleware - one database connection shared by the whole request.
* SecurityHeadersMiddleware   - security headers added to every response.

The Content-Security-Policy matches the project rule "no inline styles and no inline scripts":
only files served from our own domain may run or style the page (plus Google Fonts for the font).
"""
import logging
import time

from django.conf import settings

from apps.core.components import PREFETCH_CACHE_SECONDS, SLOW_REQUEST_MS
from apps.core.db import begin_request, end_request, request_stats

logger = logging.getLogger(__name__)

CSP = '; '.join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self'",
    "font-src 'self'",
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
    Makes every db_cursor() call during one request share a single connection (see apps/core/db.py),
    and measures the request.

    It sits near the top of MIDDLEWARE so the current-user lookup, the views and the template
    context processors all use the same connection. The connection is opened only when
    something first asks for it and is always closed when the response is done, even on errors.

    Timing: a Server-Timing header with the total time, the time in the database, the number of
    queries and the number of connections is added for site administrators (and always while
    DEBUG is on). Open the browser's developer tools, Network tab, click a request, Timing.
    Visitors and ordinary members never see it. Any request slower than SLOW_REQUEST_MS is
    also written to the log, so slow clicks show up in Vercel's logs.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        started = time.perf_counter()
        token = begin_request()
        try:
            response = self.get_response(request)
            self._report(request, response, (time.perf_counter() - started) * 1000, request_stats())
            return response
        finally:
            end_request(token)

    @staticmethod
    def _report(request, response, total_ms, stats):
        if stats is None:
            return
        user = getattr(request, 'current_user', None)
        if settings.DEBUG or (user and user.get('is_admin')):
            queries = stats['queries']
            connections = stats['connections']
            response['Server-Timing'] = (
                f'total;dur={total_ms:.1f}, '
                f'db;dur={stats["query_ms"]:.1f};desc="{queries} {"query" if queries == 1 else "queries"}", '
                f'connect;dur={stats["connect_ms"]:.1f};desc="{connections} {"connection" if connections == 1 else "connections"}"'
            )
        if total_ms >= SLOW_REQUEST_MS:
            logger.warning(
                'Slow request: %s %s -> %s in %.0f ms (database %.0f ms in %d queries, '
                'connecting %.0f ms for %d connection(s))',
                request.method, request.path, response.status_code, total_ms,
                stats['query_ms'], stats['queries'], stats['connect_ms'], stats['connections'],
            )


class SecurityHeadersMiddleware:
    """
    Adds the headers Django does not set by itself. Never replaces one a view already set.

    It also lets the browser keep a page it loaded ahead of a click (see static/js/prefetch.js) for a few
    seconds, which is what makes the click instant. Only those "load ahead" requests get this. Every
    normal page view stays uncached, so a page is never stale after you post, join or send something.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.headers.setdefault('Content-Security-Policy', CSP)
        response.headers.setdefault('Permissions-Policy', PERMISSIONS_POLICY)
        if (request.method == 'GET' and response.status_code == 200 and 'Cache-Control' not in response.headers
                and (request.headers.get('Sec-Purpose', '') or request.headers.get('Purpose', '')).startswith('prefetch')):
            response.headers['Cache-Control'] = f'private, max-age={PREFETCH_CACHE_SECONDS}'
        return response