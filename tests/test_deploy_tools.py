"""The tools used around deployment: smoke_test (checks a live site) and the demo-password warning."""
from io import StringIO
from unittest import mock

from django.contrib.auth.hashers import make_password
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, SimpleTestCase, override_settings

from apps.core.management.commands.check_db import admins_with_demo_password
from apps.core.management.commands.smoke_test import Response, run_smoke
from tests.base import DBTestCase, execute, make_user


def client_fetcher(client):
    """Let run_smoke talk to the Django test client instead of a real website."""
    def fetch(path):
        r = client.get(path)
        headers = {k.lower(): v for k, v in r.headers.items()}
        if r.cookies:
            headers['set-cookie'] = '; '.join(m.output(header='') for m in r.cookies.values())
        raw = b''.join(r.streaming_content) if r.streaming else r.content
        body = raw.decode('utf-8', errors='replace')
        return Response(r.status_code, headers, body, headers.get('location', ''))
    return fetch


@override_settings(DEBUG=False, ALLOWED_HOSTS=['testserver'], SECURE_HSTS_SECONDS=31536000, SESSION_COOKIE_SECURE=True,
                   STORAGES={'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
                             'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
class SmokeTestAgainstTheApp(DBTestCase):
    def failures(self, https=False, fetch=None):
        results = run_smoke(fetch or client_fetcher(Client()), https=https)
        return [name for passed, name, _ in results if not passed], results

    def test_a_healthy_site_passes_every_check(self):
        failed, results = self.failures()
        # In tests static files are served by the finders, not WhiteNoise, so ignore only the stylesheet fetch.
        self.assertEqual([f for f in failed if f != 'A stylesheet loads' and f != 'The JavaScript file loads'], [])
        self.assertGreaterEqual(len(results), 12)

    def test_https_adds_the_hsts_check(self):
        names = [name for _, name, _ in self.failures(https=True)[1]]
        self.assertIn('HSTS is on (https only)', names)
        self.assertNotIn('HSTS is on (https only)', [n for _, n, _ in self.failures(https=False)[1]])

    def test_a_site_with_debug_on_is_reported(self):
        with override_settings(DEBUG=True):
            failed, _ = self.failures()
        self.assertIn('No debug details are shown', failed)

    def test_a_site_missing_headers_is_reported(self):
        real = client_fetcher(Client())

        def stripped(path):
            r = real(path)
            return Response(r.status, {k: v for k, v in r.headers.items() if k != 'content-security-policy'}, r.body, r.location)
        self.assertIn('Security headers are sent', self.failures(fetch=stripped)[0])

    def test_a_site_that_is_down_fails_the_basic_checks(self):
        def down(path):
            return Response(502, {}, 'Bad gateway', '')
        failed, _ = self.failures(fetch=down)
        for name in ('Health page answers "ok"', 'Login page opens', 'Home page opens',
                     'Unknown pages show the friendly 404'):
            self.assertIn(name, failed)

    def test_a_private_page_left_open_is_reported(self):
        real = client_fetcher(Client())

        def open_admin(path):
            return Response(200, {}, 'secret admin', '') if path == '/admin-panel/' else real(path)
        self.assertIn('Private page /admin-panel/ is closed to guests', self.failures(fetch=open_admin)[0])


class SmokeCommandTests(SimpleTestCase):
    def test_the_address_must_start_with_http(self):
        with self.assertRaises(CommandError):
            call_command('smoke_test', 'cityconnect.vercel.app', stdout=StringIO())

    def test_an_unreachable_site_gives_a_clear_error(self):
        import urllib.error
        with mock.patch('apps.core.management.commands.smoke_test.run_smoke', side_effect=urllib.error.URLError('no route')):
            with self.assertRaisesMessage(CommandError, 'Could not reach'):
                call_command('smoke_test', 'https://example.invalid', stdout=StringIO())

    def test_pass_and_fail_lines_and_exit_status(self):
        out = StringIO()
        with mock.patch('apps.core.management.commands.smoke_test.run_smoke', return_value=[(True, 'A', ''), (False, 'B', 'why')]):
            with self.assertRaises(CommandError):
                call_command('smoke_test', 'https://x.vercel.app', stdout=out)
        text = out.getvalue()
        self.assertIn('[PASS] A', text)
        self.assertIn('[FAIL] B', text)
        self.assertIn('why', text)
        self.assertIn('1 passed, 1 failed', text)


class DemoPasswordWarningTests(DBTestCase):
    def test_admins_with_the_published_demo_password_are_listed(self):
        risky = make_user('ria', is_admin=True)
        execute('UPDATE users SET password = %s WHERE userid = %s', make_password('riapass'), risky['userid'])
        safe = make_user('boss', is_admin=True)
        execute('UPDATE users SET password = %s WHERE userid = %s', make_password('a-long-private-pass-9'), safe['userid'])
        member = make_user('nila')
        execute('UPDATE users SET password = %s WHERE userid = %s', make_password('nilapass'), member['userid'])
        self.assertEqual(admins_with_demo_password(), ['ria'])

    def test_nobody_is_listed_once_the_passwords_are_changed(self):
        make_user('boss', is_admin=True)
        self.assertEqual(admins_with_demo_password(), [])