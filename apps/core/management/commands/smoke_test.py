"""
python manage.py smoke_test https://your-app.vercel.app

Visits the LIVE website like a stranger would and checks the basics: the site is up, pages and
styles load, security headers are present, private pages are closed and errors stay friendly.
It never signs in and never changes anything. Exit code 1 = at least one check failed.
"""
import re
import urllib.error
import urllib.request
from collections import namedtuple

from django.core.management.base import BaseCommand, CommandError

Response = namedtuple('Response', 'status headers body location')

DEBUG_LEAKS = ("You're seeing this error", 'Traceback (most recent call last)', 'DEBUG = True', 'settings.py')


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class HttpFetcher:
    """Fetches pages from a real website. Redirects are reported, not followed."""

    def __init__(self, base_url, timeout=45):
        self.base = base_url.rstrip('/')
        self.timeout = timeout
        self.opener = urllib.request.build_opener(_NoRedirect)

    def __call__(self, path):
        request = urllib.request.Request(self.base + path, headers={'User-Agent': 'CityConnect-smoke-test/1.0'})
        try:
            reply = self.opener.open(request, timeout=self.timeout)
        except urllib.error.HTTPError as error:
            reply = error
        body = reply.read().decode('utf-8', errors='replace')
        headers = {k.lower(): v for k, v in reply.headers.items()}
        return Response(reply.status if hasattr(reply, 'status') else reply.code, headers, body, headers.get('location', ''))


def run_smoke(fetch, https):
    """Return a list of (passed, name, detail). `fetch(path)` returns a Response."""
    results = []

    def check(name, passed, detail=''):
        results.append((bool(passed), name, '' if passed else detail))

    health = fetch('/health/')
    check('Health page answers "ok"', health.status == 200 and health.body.strip() == 'ok', f'status {health.status}')

    login = fetch('/login/')
    check('Login page opens', login.status == 200 and 'csrfmiddlewaretoken' in login.body, f'status {login.status}')
    check('Home page opens', fetch('/').status == 200, 'the home page did not return 200')

    css_links = re.findall(r'href="(/static/[^"]+\.css)"', login.body)
    check('Pages link to their stylesheets', bool(css_links), 'no /static/ CSS link found on the login page')
    if css_links:
        css = fetch(css_links[0])
        check('A stylesheet loads', css.status == 200 and 'text/css' in css.headers.get('content-type', ''),
              f'{css_links[0]} gave status {css.status}. Did you run collectstatic and push the staticfiles folder?')
    scripts = re.findall(r'src="(/static/[^"]+\.js)"', login.body)
    if scripts:
        js = fetch(scripts[0])
        check('The JavaScript file loads', js.status == 200, f'{scripts[0]} gave status {js.status}')

    h = login.headers
    check('Security headers are sent',
          all(k in h for k in ('content-security-policy', 'x-frame-options', 'x-content-type-options', 'permissions-policy')),
          'one of Content-Security-Policy / X-Frame-Options / X-Content-Type-Options / Permissions-Policy is missing')
    check('CSP blocks inline scripts', "script-src 'self'" in h.get('content-security-policy', '')
          and 'unsafe-inline' not in h.get('content-security-policy', ''), 'the Content-Security-Policy is weaker than expected')
    if https:
        check('HSTS is on (https only)', 'strict-transport-security' in h,
              'Strict-Transport-Security is missing. Is DEBUG still True on Vercel?')
        cookie = login.headers.get('set-cookie', '')
        check('Cookies are marked Secure', 'secure' in cookie.lower() or not cookie, 'a cookie is missing the Secure flag')

    for path in ('/dashboard/', '/admin-panel/', '/mail/inbox/', '/notifications/'):
        r = fetch(path)
        check(f'Private page {path} is closed to guests',
              r.status in (301, 302, 303) and '/login/' in r.location, f'status {r.status}, location "{r.location}"')

    missing = fetch('/this-page-does-not-exist/')
    check('Unknown pages show the friendly 404', missing.status == 404 and 'Page not found' in missing.body,
          f'status {missing.status}')
    leaked = [t for t in DEBUG_LEAKS if t in missing.body]
    check('No debug details are shown', not leaked, 'the page shows debug text: ' + ', '.join(leaked) + '. Set DEBUG=False.')

    admin_post = fetch('/logout/')
    check('Logout cannot be triggered by a plain link', admin_post.status == 405, f'status {admin_post.status}')
    return results


class Command(BaseCommand):
    help = 'Check a deployed CityConnect website from the outside (read-only).'

    def add_arguments(self, parser):
        parser.add_argument('url', help='Address of the live site, for example https://cityconnect.vercel.app')

    def handle(self, *args, **options):
        url = options['url'].strip().rstrip('/')
        if not url.startswith(('http://', 'https://')):
            raise CommandError('Start the address with https://  (example: https://cityconnect.vercel.app)')
        self.stdout.write(f'Checking {url} (the first request can take a few seconds while the site wakes up)...\n')
        try:
            results = run_smoke(HttpFetcher(url), https=url.startswith('https://'))
        except (urllib.error.URLError, OSError) as exc:
            raise CommandError(f'Could not reach {url}: {exc}\nCheck the address and that the deployment finished.') from exc
        for passed, name, detail in results:
            if passed:
                self.stdout.write(self.style.SUCCESS(f'[PASS] {name}'))
            else:
                self.stdout.write(self.style.ERROR(f'[FAIL] {name}') + f'\n         {detail}')
        failed = sum(1 for passed, _, _ in results if not passed)
        self.stdout.write(f'\n{len(results) - failed} passed, {failed} failed.')
        if failed:
            raise CommandError('The live site did not pass every check. Fix the FAIL lines above.')
        self.stdout.write(self.style.SUCCESS('The live site looks healthy.'))