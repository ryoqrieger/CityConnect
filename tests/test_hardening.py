"""Hardening: security headers, friendly error pages, the deploy checker and a source sweep."""
import re
from pathlib import Path
from types import SimpleNamespace

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, SimpleTestCase, override_settings

from apps.core.management.commands.check_deploy import run_checks
from tests.base import DBTestCase, login, make_user

ROOT = Path(__file__).resolve().parent.parent


class HeaderTests(DBTestCase):
    def test_every_kind_of_page_carries_the_headers(self):
        member = login(make_user('me'))
        for client, url in ((Client(), '/'), (Client(), '/login/'), (member, '/dashboard/'), (member, '/nope/')):
            h = client.get(url).headers
            self.assertEqual(h['X-Content-Type-Options'], 'nosniff', url)
            self.assertEqual(h['X-Frame-Options'], 'DENY', url)
            self.assertEqual(h['Referrer-Policy'], 'strict-origin-when-cross-origin', url)
            self.assertIn('camera=()', h['Permissions-Policy'], url)
            self.assertIn('Content-Security-Policy', h, url)

    def test_the_csp_forbids_inline_code_and_framing(self):
        csp = Client().get('/').headers['Content-Security-Policy']
        self.assertIn("script-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn("object-src 'none'", csp)
        self.assertNotIn('unsafe-inline', csp)
        self.assertNotIn('unsafe-eval', csp)
        self.assertNotRegex(csp, r"script-src[^;]*https?:")

    def test_the_csp_allows_everything_the_pages_load(self):
        """Every stylesheet/script/font host used by the base page must be allowed by the policy."""
        csp = Client().get('/').headers['Content-Security-Policy']
        html = Client().get('/').content.decode()
        for host in set(re.findall(r'(?:src|href)="https://([^/"]+)', html)):
            self.assertIn(host, csp, host)

    def test_cookies_are_lax_and_http_only(self):
        c = Client()
        make_user('me')
        r = c.post('/login/', {'username': 'me', 'password': 'Passw0rd!x'})
        cookie = r.cookies['sessionid']
        self.assertTrue(cookie['httponly'])
        self.assertEqual(cookie['samesite'], 'Lax')


@override_settings(DEBUG=False, ALLOWED_HOSTS=['testserver'])
class ErrorPageTests(DBTestCase):
    def test_not_found_page_is_in_the_site_style_for_guests_and_members(self):
        for client in (Client(), login(make_user('me'))):
            r = client.get('/no/such/page/')
            self.assertEqual(r.status_code, 404)
            html = r.content.decode()
            self.assertIn('Page not found', html)
            self.assertIn('css/site', html)
            self.assertIn('class="sidebar', html)

    def test_forbidden_page_for_non_admins(self):
        r = login(make_user('me')).get('/admin-panel/')
        self.assertEqual(r.status_code, 403)
        self.assertIn('You are not allowed here', r.content.decode())

    def test_missing_pages_inside_the_app_use_the_same_page(self):
        r = login(make_user('me', is_admin=True)).get('/events/99999999/')
        self.assertEqual(r.status_code, 404)
        self.assertIn('Page not found', r.content.decode())

    def test_a_missing_csrf_token_shows_a_friendly_expired_page(self):
        client = Client(enforce_csrf_checks=True)
        r = client.post('/login/', {'username': 'a', 'password': 'b'})
        self.assertEqual(r.status_code, 403)
        self.assertIn('That page has expired', r.content.decode())

    def test_a_crash_shows_the_500_page_without_details(self):
        from unittest import mock
        client = Client(raise_request_exception=False)
        with mock.patch('apps.core.views.render', side_effect=RuntimeError('secret internals')), \
                self.assertLogs('django.request', 'ERROR'):
            r = client.get('/about/')
        self.assertEqual(r.status_code, 500)
        html = r.content.decode()
        self.assertIn('Something went wrong', html)
        self.assertNotIn('secret internals', html)
        self.assertNotIn('Traceback', html)

    def test_a_bad_request_page_exists(self):
        r = Client().get('/', HTTP_HOST='evil.example')
        self.assertEqual(r.status_code, 400)

    def test_error_templates_contain_nothing_inline(self):
        for name in ('400', '403', '404', '500'):
            text = (ROOT / 'templates' / f'{name}.html').read_text(encoding='utf-8')
            self.assertNotRegex(text, r'style=|<style|<script(?![^>]*src=)')


def make_static(tmp, collected=True):
    """A tiny fake static folder + collectstatic output, so the static-files check can be tested."""
    import json
    src, out = Path(tmp) / 'static', Path(tmp) / 'staticfiles'
    (src / 'css').mkdir(parents=True)
    (out / 'css').mkdir(parents=True)
    (src / 'css' / 'a.css').write_text('body{}')
    if collected:
        (out / 'css' / 'a.1234.css').write_text('body{}')
        (out / 'staticfiles.json').write_text(json.dumps({'paths': {'css/a.css': 'css/a.1234.css'}, 'version': '1.1'}))
    return src, out


def good_settings(**over):
    import tempfile
    src, out = make_static(tempfile.mkdtemp())
    base = dict(STATIC_ROOT=out, STATICFILES_DIRS=[src], DEBUG=False, SECRET_KEY='q9XzL2mV7pR4tY8wB3nC6hJ1dF5gK0sA' * 2 + 'e7U', ALLOWED_HOSTS=['cityconnect.vercel.app'],
                CSRF_TRUSTED_ORIGINS=['https://cityconnect.vercel.app'], SESSION_COOKIE_SECURE=True,
                CSRF_COOKIE_SECURE=True, SECURE_HSTS_SECONDS=31536000,
                DATABASE_URL='postgresql://u:p@ep-x.neon.tech/neondb?sslmode=require',
                EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend', EMAIL_HOST_USER='a@b.com',
                EMAIL_HOST_PASSWORD='app-pass', LOGGING={'root': {'level': 'WARNING'}},
                STORAGES={'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage'}})
    base.update(SENTRY_DSN='https://key@o0.ingest.sentry.io/1')
    base.update(over)
    return SimpleNamespace(**base)


def levels(conf):
    return [level for level, _ in run_checks(conf)]


class CheckDeployTests(SimpleTestCase):
    def test_good_settings_pass_with_no_problems(self):
        self.assertEqual(set(levels(good_settings())), {'OK'})

    def test_each_dangerous_setting_is_a_failure(self):
        bad = {'DEBUG': True, 'SECRET_KEY': 'short', 'SECRET_KEY ': 'change-me-' * 8, 'ALLOWED_HOSTS': [],
               'ALLOWED_HOSTS ': ['*'], 'CSRF_TRUSTED_ORIGINS': [], 'CSRF_TRUSTED_ORIGINS ': ['http://x.com'],
               'SESSION_COOKIE_SECURE': False, 'DATABASE_URL': 'postgresql://u:p@localhost:5432/db',
               'DATABASE_URL ': 'postgresql://u:p@ep-x.neon.tech/neondb',
               'EMAIL_BACKEND': 'django.core.mail.backends.console.EmailBackend', 'EMAIL_HOST_PASSWORD': ''}
        for key, value in bad.items():
            self.assertIn('FAIL', levels(good_settings(**{key.strip(): value})), key)

    def test_static_files_must_be_collected_and_current(self):
        import tempfile
        src, out = make_static(tempfile.mkdtemp(), collected=False)
        bad = good_settings(STATIC_ROOT=out, STATICFILES_DIRS=[src])
        self.assertIn('collectstatic', [m for lvl, m in run_checks(bad) if lvl == 'FAIL'][0])
        src, out = make_static(tempfile.mkdtemp())
        (src / 'css' / 'new.css').write_text('p{}')
        stale = [m for lvl, m in run_checks(good_settings(STATIC_ROOT=out, STATICFILES_DIRS=[src])) if lvl == 'FAIL']
        self.assertEqual(len(stale), 1)
        self.assertIn('css/new.css', stale[0])
        (out / 'css' / 'a.1234.css').unlink()
        gone = [m for lvl, m in run_checks(good_settings(STATIC_ROOT=out, STATICFILES_DIRS=[src])) if lvl == 'FAIL']
        self.assertIn('2 static file(s)', gone[0])

    def test_advice_only_items_are_warnings(self):
        self.assertEqual(levels(good_settings(SECURE_HSTS_SECONDS=0)).count('WARN'), 1)
        self.assertNotIn('FAIL', levels(good_settings(LOGGING={'root': {'level': 'CRITICAL'}})))
        self.assertIn('WARN', levels(good_settings(ALLOWED_HOSTS=['localhost', 'x.vercel.app'])))

    def test_the_command_fails_for_the_test_environment_and_names_the_problems(self):
        from io import StringIO
        out = StringIO()
        with override_settings(DEBUG=True), self.assertRaises(CommandError):
            call_command('check_deploy', stdout=out)
        self.assertIn('[FAIL] DEBUG is on', out.getvalue())

    @override_settings(DEBUG=False, SESSION_COOKIE_SECURE=True, CSRF_COOKIE_SECURE=True, SECURE_HSTS_SECONDS=1,
                       SECRET_KEY='q9XzL2mV7pR4tY8wB3nC6hJ1dF5gK0sA' * 2 + 'e7U', ALLOWED_HOSTS=['x.vercel.app'],
                       CSRF_TRUSTED_ORIGINS=['https://x.vercel.app'], DATABASE_URL='postgresql://u:p@ep.neon.tech/n?sslmode=require',
                       EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend', EMAIL_HOST_USER='a', EMAIL_HOST_PASSWORD='b',
                       STORAGES={'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
                                 'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage'}})
    def test_the_command_passes_for_good_settings(self):
        import tempfile
        from io import StringIO
        src, root = make_static(tempfile.mkdtemp())
        out = StringIO()
        with override_settings(STATIC_ROOT=root, STATICFILES_DIRS=[src]):
            call_command('check_deploy', stdout=out)
        self.assertIn('Ready for deployment.', out.getvalue())


class SourceSweepTests(SimpleTestCase):
    """The project rules, checked automatically so a later change cannot quietly break them."""

    def files(self, folder, suffix):
        return [p for p in (ROOT / folder).rglob(f'*{suffix}') if '__pycache__' not in p.parts]

    def test_templates_have_no_inline_style_script_or_handler(self):
        bad = []
        for path in self.files('templates', '.html'):
            text = re.sub(r'\{#.*?#\}|\{% comment %\}.*?\{% endcomment %\}', '', path.read_text(encoding='utf-8'), flags=re.S)
            if re.search(r'\sstyle\s*=|<style|\son[a-z]+\s*=\s*["\']|javascript:|<script(?![^>]*\ssrc=)', text, re.I):
                bad.append(path.name)
        self.assertEqual(bad, [])

    def test_templates_never_switch_off_escaping(self):
        bad = [p.name for p in self.files('templates', '.html')
               if re.search(r'\|\s*safe\b|autoescape\s+off|\|\s*safeseq', p.read_text(encoding='utf-8'))]
        self.assertEqual(bad, [])
        for path in self.files('apps', '.py'):
            self.assertNotRegex(path.read_text(encoding='utf-8'), r'mark_safe|format_html\(', path.name)

    def test_every_template_extends_base_or_is_a_fragment(self):
        for path in self.files('templates', '.html'):
            if path.parent.name in ('includes',) or path.name in ('500.html', 'base.html') or path.name.startswith('_'):
                continue
            self.assertIn("{% extends", path.read_text(encoding='utf-8')[:200], str(path))

    def test_css_colours_live_only_in_the_variables_block(self):
        """Every colour is written once, in the :root block of site.css; the rest of the file uses var(--...)."""
        bad = []
        for path in self.files('static/css', '.css'):
            text = path.read_text(encoding='utf-8')
            tokens = re.search(r':root\s*\{.*?\n\}', text, re.S)
            if tokens:
                text = text.replace(tokens.group(0), '\n' * tokens.group(0).count('\n'), 1)
            for n, line in enumerate(text.splitlines(), 1):
                if re.search(r'#[0-9a-fA-F]{3,8}\b', line) or re.search(r'\brgba?\(', line):
                    bad.append(f'{path.name}:{n}')
        self.assertEqual(bad, [])

    def test_javascript_does_not_write_html_from_data(self):
        for path in self.files('static/js', '.js'):
            text = path.read_text(encoding='utf-8')
            self.assertNotRegex(text, r'\.innerHTML\s*=\s*[^\'";\s]', path.name)
            self.assertNotRegex(text, r'\beval\(|document\.write|insertAdjacentHTML', path.name)

    def test_no_dangerous_python_calls_or_hard_coded_secrets(self):
        for path in self.files('apps', '.py') + self.files('config', '.py'):
            text = path.read_text(encoding='utf-8')
            self.assertNotRegex(text, r'\beval\(|\bexec\(|pickle|shell=True|os\.system', path.name)
            self.assertNotRegex(text, r'(?i)(password|secret_key|api_key|token)\s*=\s*[\'"][^\'"]{6,}[\'"]', path.name)

    def test_sql_is_always_parameterised(self):
        """No `%` string formatting, `.format()` or `+` joins on a query; f-strings may only insert named constants."""
        allowed = re.compile(r"\{(_?[A-Za-z_]+(\([a-z_, ]*\))?|spec\['[a-z_]+'\]|TABS\[tab\]\[[01]\]|_TAB_CONDITIONS\[tab\])\}")
        for path in self.files('apps', '.py'):
            text = path.read_text(encoding='utf-8')
            for call in re.findall(r'execute\(\s*(f?)("""|\'\'\'|"|\')(.*?)\2\s*[,)]', text, re.S):
                is_f, _, body = call
                if is_f:
                    for expr in re.findall(r'\{[^}]*\}', body):
                        self.assertRegex(expr, allowed, f'{path.name}: {expr}')
                self.assertNotRegex(body, r"'\s*%\s*\(|\.format\(", path.name)
            self.assertNotRegex(text, r'execute\([^\n]*["\']\s*%\s*[(\w]', path.name)

    def test_env_example_lists_every_setting_read_with_decouple(self):
        settings_text = (ROOT / 'config' / 'settings.py').read_text(encoding='utf-8')
        needed = set(re.findall(r"config\('([A-Z_]+)'", settings_text))
        example = (ROOT / '.env.example').read_text(encoding='utf-8') if (ROOT / '.env.example').exists() else None
        if example is not None:
            for name in needed:
                self.assertIn(name + '=', example, name)