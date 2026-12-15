"""One database connection per web request, and signed-cookie sessions (Sprint 8)."""
from unittest import mock

from django.conf import settings
from django.contrib.sessions.models import Session
from django.core import mail
from django.test import Client, RequestFactory
from django.urls import reverse

from apps.core import db
from apps.core.db import db_cursor
from apps.core.middleware import RequestConnectionMiddleware
from tests.base import DBTestCase, execute, login, make_user, one, q
from tests.test_accounts_signup import code_from, form


class CountConnections:
    """Context manager: counts (and remembers) every connection apps.core.db opens."""

    def __enter__(self):
        real = db.connect_db
        self.opened = []

        def counting():
            conn = real()
            self.opened.append(conn)
            return conn

        self.patcher = mock.patch('apps.core.db.connect_db', side_effect=counting)
        self.patcher.start()
        return self

    def __exit__(self, *exc):
        self.patcher.stop()


def interest_names():
    return {row['interest_name'] for row in q('SELECT interest_name FROM interest')}


def add_interest(cur, name):
    cur.execute("INSERT INTO interest (interest_name, category) VALUES (%s, 'Test')", (name,))


class SharedConnectionTests(DBTestCase):
    def test_outside_a_request_every_call_opens_its_own_connection(self):
        with CountConnections() as counter:
            for _ in range(3):
                with db_cursor() as cur:
                    cur.execute('SELECT 1 AS x')
        self.assertEqual(len(counter.opened), 3)
        self.assertTrue(all(conn.closed for conn in counter.opened))

    def test_inside_a_request_calls_share_one_connection(self):
        with CountConnections() as counter:
            token = db.begin_request()
            try:
                for _ in range(4):
                    with db_cursor() as cur:
                        cur.execute('SELECT 1 AS x')
                self.assertEqual(len(counter.opened), 1)
                self.assertFalse(counter.opened[0].closed, 'stays open until the request ends')
            finally:
                db.end_request(token)
        self.assertTrue(counter.opened[0].closed, 'closed when the request ends')

    def test_a_request_that_never_queries_never_connects(self):
        with CountConnections() as counter:
            db.end_request(db.begin_request())
        self.assertEqual(counter.opened, [])

    def test_sharing_stops_when_the_request_ends(self):
        db.end_request(db.begin_request())
        with CountConnections() as counter:
            with db_cursor() as cur:
                cur.execute('SELECT 1 AS x')
        self.assertEqual(len(counter.opened), 1)
        self.assertTrue(counter.opened[0].closed)

    def test_a_nested_block_gets_its_own_connection(self):
        with CountConnections() as counter:
            token = db.begin_request()
            try:
                with db_cursor() as outer:
                    outer.execute('SELECT 1 AS x')
                    with db_cursor() as inner:
                        inner.execute('SELECT 2 AS x')
                    self.assertTrue(counter.opened[1].closed, 'the nested connection is closed right away')
                    self.assertFalse(counter.opened[0].closed)
            finally:
                db.end_request(token)
        self.assertEqual(len(counter.opened), 2)

    def test_nested_commit_is_independent_of_the_outer_block(self):
        token = db.begin_request()
        try:
            with self.assertRaises(RuntimeError):
                with db_cursor(commit=True) as outer:
                    add_interest(outer, 'outer-write')
                    with db_cursor(commit=True) as inner:
                        add_interest(inner, 'inner-write')
                    raise RuntimeError('outer block fails after the inner one committed')
        finally:
            db.end_request(token)
        names = interest_names()
        self.assertIn('inner-write', names)
        self.assertNotIn('outer-write', names)

    def test_an_error_leaves_the_connection_usable(self):
        with CountConnections() as counter:
            token = db.begin_request()
            try:
                with self.assertRaises(Exception):
                    with db_cursor() as cur:
                        cur.execute('SELECT 1/0')
                with db_cursor() as cur:
                    cur.execute('SELECT 5 AS x')
                    self.assertEqual(cur.fetchone()['x'], 5)
            finally:
                db.end_request(token)
        self.assertEqual(len(counter.opened), 1, 'no need to reconnect after an error')

    def test_error_rolls_back_only_the_failed_block(self):
        token = db.begin_request()
        try:
            with db_cursor(commit=True) as cur:
                add_interest(cur, 'kept')
            with self.assertRaises(RuntimeError):
                with db_cursor(commit=True) as cur:
                    add_interest(cur, 'lost')
                    raise RuntimeError('boom')
            with db_cursor(commit=True) as cur:
                add_interest(cur, 'kept-too')
        finally:
            db.end_request(token)
        names = interest_names()
        self.assertTrue({'kept', 'kept-too'} <= names)
        self.assertNotIn('lost', names)

    def test_uncommitted_work_is_not_saved_when_the_request_ends(self):
        token = db.begin_request()
        try:
            with db_cursor() as cur:  # commit=False on purpose
                add_interest(cur, 'never-committed')
        finally:
            db.end_request(token)
        self.assertNotIn('never-committed', interest_names())

    def test_a_connection_closed_behind_our_back_is_reopened(self):
        with CountConnections() as counter:
            token = db.begin_request()
            try:
                with db_cursor() as cur:
                    cur.execute('SELECT 1 AS x')
                counter.opened[0].close()
                with db_cursor() as cur:
                    cur.execute('SELECT 2 AS x')
                    self.assertEqual(cur.fetchone()['x'], 2)
            finally:
                db.end_request(token)
        self.assertEqual(len(counter.opened), 2)


class MiddlewareTests(DBTestCase):
    def test_runs_after_whitenoise_and_before_anything_that_reads_the_database(self):
        order = settings.MIDDLEWARE
        mine = order.index('apps.core.middleware.RequestConnectionMiddleware')
        self.assertGreater(mine, order.index('whitenoise.middleware.WhiteNoiseMiddleware'))
        self.assertLess(mine, order.index('apps.accounts.middleware.CurrentUserMiddleware'))

    def test_connection_is_closed_even_when_the_view_crashes(self):
        def crashing_view(request):
            with db_cursor() as cur:
                cur.execute('SELECT 1 AS x')
            raise RuntimeError('view crashed')

        with CountConnections() as counter:
            with self.assertRaises(RuntimeError):
                RequestConnectionMiddleware(crashing_view)(RequestFactory().get('/'))
        self.assertEqual(len(counter.opened), 1)
        self.assertTrue(counter.opened[0].closed)
        self.assertIsNone(db._current.get(), 'nothing is left shared after the request')

    def test_pages_without_database_work_open_no_connection(self):
        with CountConnections() as counter:
            self.assertEqual(Client().get(reverse('core:about')).status_code, 200)
            self.assertEqual(Client().get('/static/does-not-exist.css').status_code, 404)
        self.assertEqual(counter.opened, [])

    def test_a_signed_in_click_uses_exactly_one_connection(self):
        me = make_user('ria')
        client = login(me)
        urls = [reverse('accounts:dashboard'), reverse('social:friends'), reverse('mail:inbox'),
                reverse('groups:list'), reverse('events:list'), reverse('notifications:list')]
        for url in urls:
            with CountConnections() as counter:
                response = client.get(url)
            self.assertEqual(response.status_code, 200, url)
            self.assertEqual(len(counter.opened), 1, f'{url} opened {len(counter.opened)} connections')
            self.assertTrue(counter.opened[0].closed, url)

    def test_a_write_request_also_uses_one_connection(self):
        me, friend = make_user('ria'), make_user('tahm')
        client = login(me)
        with CountConnections() as counter:
            response = client.post(reverse('social:send_request', args=[friend['userid']]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(counter.opened), 1)
        self.assertEqual(one('SELECT COUNT(*) AS n FROM friendrequest')['n'], 1)


class SignedCookieSessionTests(DBTestCase):
    def test_sessions_use_signed_cookies(self):
        self.assertEqual(settings.SESSION_ENGINE, 'django.contrib.sessions.backends.signed_cookies')

    def test_signing_in_writes_no_session_row(self):
        client = login(make_user('ria'))
        self.assertIn(settings.SESSION_COOKIE_NAME, client.cookies)
        self.assertEqual(Session.objects.count(), 0)

    def test_the_session_cookie_keeps_its_safety_flags(self):
        client = login(make_user('ria'))
        morsel = client.cookies[settings.SESSION_COOKIE_NAME]
        self.assertTrue(morsel['httponly'])
        self.assertEqual(morsel['samesite'], 'Lax')
        self.assertEqual(int(morsel['max-age']), settings.SESSION_COOKIE_AGE)

    def test_a_tampered_cookie_means_signed_out(self):
        client = login(make_user('ria'))
        value = client.cookies[settings.SESSION_COOKIE_NAME].value
        client.cookies[settings.SESSION_COOKIE_NAME] = value[:-3] + ('abc' if not value.endswith('abc') else 'xyz')
        response = client.get(reverse('accounts:dashboard'))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response['Location'].startswith('/login/'))

    def test_logging_out_clears_the_session(self):
        client = login(make_user('ria'))
        self.assertEqual(client.post('/logout/').status_code, 302)
        self.assertEqual(client.get(reverse('accounts:dashboard')).status_code, 302)

    def test_restricting_a_user_signs_them_out_on_the_next_click(self):
        me = make_user('ria')
        client = login(me)
        self.assertEqual(client.get(reverse('accounts:dashboard')).status_code, 200)
        execute('UPDATE users SET is_restricted = TRUE WHERE userid = %s', me['userid'])
        self.assertEqual(client.get(reverse('accounts:dashboard')).status_code, 302)

    def test_losing_admin_rights_takes_effect_on_the_next_click(self):
        admin = make_user('ria', is_admin=True)
        client = login(admin)
        self.assertEqual(client.get('/admin-panel/').status_code, 200)
        execute('UPDATE users SET is_admin = FALSE WHERE userid = %s', admin['userid'])
        self.assertEqual(client.get('/admin-panel/').status_code, 403)


class ReplayedSignupCookieTests(DBTestCase):
    """The signup lives in a signed cookie; sending an old copy again must not give extra guesses."""

    def start_signup(self):
        client = Client()
        client.post('/signup/', form())
        real_code = code_from(mail.outbox[0])
        original_cookie = client.cookies[settings.SESSION_COOKIE_NAME].value
        wrong = '000000' if real_code != '000000' else '111111'
        return client, real_code, wrong, original_cookie

    def test_replaying_the_first_cookie_does_not_reset_the_wrong_guess_count(self):
        client, real_code, wrong, original_cookie = self.start_signup()
        for _ in range(5):
            client.cookies[settings.SESSION_COOKIE_NAME] = original_cookie  # always the untouched copy
            response = client.post('/signup/verify/', {'code': wrong})
        self.assertEqual((response.status_code, response['Location']), (302, '/signup/'))

        client.cookies[settings.SESSION_COOKIE_NAME] = original_cookie
        response = client.post('/signup/verify/', {'code': real_code})  # even the right code is refused now
        self.assertEqual((response.status_code, response['Location']), (302, '/signup/'))
        self.assertEqual(q("SELECT 1 FROM users WHERE lower(username) = 'newbie'"), [])

    def test_a_new_code_after_resend_starts_with_a_fresh_count(self):
        client, real_code, wrong, _ = self.start_signup()
        for _ in range(3):
            client.post('/signup/verify/', {'code': wrong})
        session = client.session
        pending = session['signup_pending']
        pending['sent_at'] -= 10_000  # skip the resend cooldown
        session['signup_pending'] = pending
        session.save()
        client.cookies[settings.SESSION_COOKIE_NAME] = session.session_key
        client.post('/signup/resend/')
        self.assertEqual(len(mail.outbox), 2)
        new_code = code_from(mail.outbox[1])
        response = client.post('/signup/verify/', {'code': new_code})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/dashboard/')

    def test_the_session_no_longer_stores_an_attempts_counter(self):
        client, _, wrong, _ = self.start_signup()
        client.post('/signup/verify/', {'code': wrong})
        self.assertNotIn('attempts', client.session['signup_pending'])