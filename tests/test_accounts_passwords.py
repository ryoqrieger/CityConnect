"""Forgot-password emails, reset links and changing your password."""
import re
import time
from unittest import mock

from django.conf import settings
from django.core import mail
from django.test import Client

from tests.base import PASSWORD, DBTestCase, login, make_user, one

NEW = 'Brand9New!'


def reset_path():
    url = re.search(r'http://\S+/reset-password/\S+/', mail.outbox[-1].body).group(0)
    return '/' + url.split('/', 3)[3]


class ForgotPasswordTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.nila = make_user('nila', email='nila@example.com')

    def test_unknown_and_known_emails_look_the_same(self):
        c1, c2 = Client(), Client()
        r1 = c1.post('/forgot-password/', {'email': 'nobody@example.com'})
        self.assertEqual((r1.status_code, len(mail.outbox)), (302, 0))
        r2 = c2.post('/forgot-password/', {'email': 'NILA@example.com'})
        self.assertEqual((r2.status_code, len(mail.outbox)), (302, 1))
        for c in (c1, c2):
            self.assertIn('If that email is registered', c.get('/login/').content.decode())

    def test_email_mentions_expiry(self):
        Client().post('/forgot-password/', {'email': 'nila@example.com'})
        self.assertIn(f'{settings.PASSWORD_RESET_TIMEOUT // 60} minutes', mail.outbox[0].body)

    def test_login_page_links_to_it(self):
        self.assertIn(b'Forgot password?', Client().get('/login/').content)

    def test_requests_are_rate_limited(self):
        for _ in range(5):
            Client().post('/forgot-password/', {'email': 'spam@example.com'})
        self.assertIn(b'Too many', Client().post('/forgot-password/', {'email': 'spam@example.com'}).content)

    def test_email_failure_still_gives_the_generic_answer(self):
        with mock.patch('apps.core.email_service.send_mail', side_effect=Exception('smtp')):
            r = Client().post('/forgot-password/', {'email': 'nila@example.com'})
        self.assertEqual(r.status_code, 302)

    def test_signed_in_people_skip_it(self):
        self.assertEqual(login(self.nila).get('/forgot-password/').status_code, 302)


class ResetLinkTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.nila = make_user('nila', email='nila@example.com')
        Client().post('/forgot-password/', {'email': 'nila@example.com'})
        self.path = reset_path()

    def test_good_link_opens(self):
        self.assertEqual(Client().get(self.path).status_code, 200)

    def test_tampered_garbage_and_expired_links_are_refused(self):
        self.assertEqual(Client().get(self.path[:-4] + 'x/').status_code, 400)
        self.assertEqual(Client().get('/reset-password/abc/').status_code, 400)
        with mock.patch('django.core.signing.time.time', return_value=time.time() + settings.PASSWORD_RESET_TIMEOUT + 60):
            self.assertEqual(Client().get(self.path).status_code, 400)

    def test_new_password_must_be_valid(self):
        c = Client()
        self.assertIn(b'entirely numeric', c.post(self.path, {'password': '12345678', 'password2': '12345678'}).content)
        self.assertIn(b'do not match', c.post(self.path, {'password': NEW, 'password2': 'nope'}).content)
        self.assertEqual(c.post(self.path, {'password': 'nila', 'password2': 'nila'}).status_code, 200)

    def test_reset_works_once_and_signs_out_other_devices(self):
        other = login(self.nila)
        r = Client().post(self.path, {'password': NEW, 'password2': NEW})
        self.assertEqual((r.status_code, r['Location']), (302, '/login/'))
        self.assertTrue(one('SELECT password FROM users WHERE username = %s', 'nila')['password'].startswith('pbkdf2_'))
        self.assertIn(b'Invalid', Client().post('/login/', {'username': 'nila', 'password': PASSWORD}).content)
        self.assertEqual(Client().post('/login/', {'username': 'nila', 'password': NEW}).status_code, 302)
        self.assertEqual(Client().get(self.path).status_code, 400, 'the link works only once')
        self.assertEqual(other.get('/dashboard/').status_code, 302)


class ChangePasswordTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.nila = make_user('nila')
        self.client = login(self.nila)

    def change(self, current=PASSWORD, new=NEW, again=None, client=None):
        return (client or self.client).post('/change-password/', {
            'current_password': current, 'password': new, 'password2': again or new})

    def test_needs_login(self):
        self.assertEqual(Client().get('/change-password/').status_code, 302)

    def test_validation_messages(self):
        self.assertIn(b'current password is not correct', self.change(current='wrong').content)
        self.assertIn(b'different from your current', self.change(new=PASSWORD).content)
        self.assertIn(b'do not match', self.change(again='x').content)

    def test_change_keeps_this_device_and_signs_out_others(self):
        other = login(self.nila)
        r = self.change()
        self.assertEqual((r.status_code, r['Location']), (302, '/dashboard/'))
        self.assertEqual(self.client.get('/dashboard/').status_code, 200)
        self.assertEqual(other.get('/dashboard/').status_code, 302)
        self.assertEqual(Client().post('/login/', {'username': 'nila', 'password': NEW}).status_code, 302)

    def test_repeated_wrong_current_passwords_lock_the_form(self):
        for _ in range(settings.LOGIN_MAX_ATTEMPTS):
            self.change(current='bad')
        self.assertIn(b'Too many', self.change().content)

    def test_csrf_is_enforced(self):
        c = Client(enforce_csrf_checks=True)
        c.cookies.update(self.client.cookies)
        self.assertEqual(c.post('/change-password/', {}).status_code, 403)

    def test_sidebar_settings_link_resolves(self):
        self.assertIn(b'href="/change-password/"', self.client.get('/dashboard/').content)