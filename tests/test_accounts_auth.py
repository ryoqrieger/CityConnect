"""Login, logout, lockout and how a signed-in session reacts to changes in the database."""
from unittest import mock

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.test import Client

from tests.base import PASSWORD, DBTestCase, execute, login, make_user, one

GENERIC = b'Invalid username or password.'


class PublicPagesTests(DBTestCase):
    def test_guest_pages_open(self):
        c = Client()
        for url in ('/', '/about/', '/login/', '/signup/', '/forgot-password/'):
            self.assertEqual(c.get(url).status_code, 200, url)

    def test_dashboard_needs_login_and_remembers_where_you_were(self):
        r = Client().get('/dashboard/')
        self.assertEqual((r.status_code, r['Location']), (302, '/login/?next=%2Fdashboard%2F'))


class LoginTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.nila = make_user('nila')
        self.ria = make_user('ria', is_admin=True)

    def post(self, username, password, client=None, **extra):
        return (client or Client()).post('/login/', {'username': username, 'password': password, **extra})

    def test_wrong_password_and_unknown_user_give_the_same_message(self):
        self.assertIn(GENERIC, self.post('nila', 'wrong').content)
        self.assertIn(GENERIC, self.post('nobody', 'wrong').content)

    def test_login_goes_to_dashboard_and_greets_by_name(self):
        c = Client()
        r = self.post('nila', PASSWORD, c)
        self.assertEqual((r.status_code, r['Location']), (302, '/dashboard/'))
        self.assertIn('Hello, nila', c.get('/dashboard/').content.decode())

    def test_admin_link_only_for_admins(self):
        self.assertIn('>Admin<', login(self.ria).get('/dashboard/').content.decode())
        self.assertNotIn('>Admin<', login(self.nila).get('/dashboard/').content.decode())

    def test_username_is_case_insensitive(self):
        self.assertEqual(self.post('NILA', PASSWORD).status_code, 302)

    def test_next_is_followed_only_when_it_stays_on_the_site(self):
        c = Client()
        self.assertEqual(c.post('/login/?next=/groups/', {'username': 'nila', 'password': PASSWORD})['Location'],
                         '/groups/')
        for bad in ('https://evil.example/x', '//evil.example', 'javascript:alert(1)'):
            r = self.post('nila', PASSWORD, next=bad)
            self.assertEqual(r['Location'], '/dashboard/', bad)

    def test_signed_in_people_skip_home_and_login(self):
        c = login(self.nila)
        self.assertEqual(c.get('/').status_code, 302)
        self.assertEqual(c.get('/login/').status_code, 302)

    def test_logout_is_post_only(self):
        c = login(self.nila)
        self.assertEqual(c.get('/logout/').status_code, 405)
        self.assertEqual(c.post('/logout/').status_code, 302)
        self.assertEqual(c.get('/dashboard/').status_code, 302)

    def test_empty_form_asks_for_both_fields(self):
        self.assertIn(b'Please enter your username', Client().post('/login/', {}).content)

    def test_csrf_is_enforced(self):
        r = Client(enforce_csrf_checks=True).post('/login/', {'username': 'nila', 'password': PASSWORD})
        self.assertEqual(r.status_code, 403)

    def test_restricted_user_is_told_only_after_the_right_password(self):
        make_user('shanto', is_restricted=True)
        self.assertIn(GENERIC, self.post('shanto', 'wrong').content)
        r = self.post('shanto', PASSWORD)
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'restricted', r.content)


class LockoutTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.nila = make_user('nila')
        make_user('ria')

    def test_too_many_wrong_passwords_lock_that_username(self):
        c = Client()
        for _ in range(settings.LOGIN_MAX_ATTEMPTS):
            r = c.post('/login/', {'username': 'nila', 'password': 'bad'})
        self.assertIn(b'Too many failed attempts', r.content)
        blocked = c.post('/login/', {'username': 'nila', 'password': PASSWORD})
        self.assertEqual(blocked.status_code, 200)
        self.assertIn(b'Too many', blocked.content)

    def test_other_usernames_are_not_affected(self):
        c = Client()
        for _ in range(settings.LOGIN_MAX_ATTEMPTS):
            c.post('/login/', {'username': 'nila', 'password': 'bad'})
        self.assertEqual(Client().post('/login/', {'username': 'ria', 'password': PASSWORD}).status_code, 302)


class SessionReactsToDatabaseTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.nila = make_user('nila')
        self.client = login(self.nila)
        self.assertEqual(self.client.get('/dashboard/').status_code, 200)

    def test_changing_the_password_signs_old_sessions_out(self):
        execute('UPDATE users SET password = %s WHERE userid = %s', make_password('another-one'), self.nila['userid'])
        self.assertEqual(self.client.get('/dashboard/').status_code, 302)
        self.assertIn(b'password was changed', self.client.get('/login/').content)

    def test_restricting_a_user_signs_them_out(self):
        execute('UPDATE users SET is_restricted = TRUE WHERE userid = %s', self.nila['userid'])
        self.assertEqual(self.client.get('/dashboard/').status_code, 302)
        self.assertIn(b'restricted', self.client.get('/login/').content)

    def test_deleting_a_user_signs_them_out(self):
        execute('DELETE FROM users WHERE userid = %s', self.nila['userid'])
        self.assertEqual(self.client.get('/dashboard/').status_code, 302)

    def test_database_error_in_the_session_lookup_does_not_crash_pages(self):
        with mock.patch('apps.accounts.repository.get_session_user', side_effect=Exception('db down')):
            self.assertEqual(self.client.get('/about/').status_code, 200)
        self.assertEqual(self.client.get('/dashboard/').status_code, 200)

    def test_admin_flag_is_read_fresh_every_request(self):
        self.assertEqual(self.client.get('/admin-panel/').status_code, 403)
        execute('UPDATE users SET is_admin = TRUE WHERE userid = %s', self.nila['userid'])
        self.assertEqual(self.client.get('/admin-panel/').status_code, 200)
        self.assertIsNotNone(one('SELECT 1 AS x FROM users WHERE is_admin'))