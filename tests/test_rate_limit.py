"""The rate limiter that lives in the rate_limit table (Sprint 8)."""
import threading
from unittest import mock

from django.urls import reverse

from apps.core.ratelimit import RateLimiter, hit_fixed_window
from tests.base import DBTestCase, execute, login, make_user, one, q
from tests.test_request_connection import CountConnections


def expire(key_prefix=''):
    """Pretend every counter's time ran out one second ago."""
    execute("UPDATE rate_limit SET expires_at = clock_timestamp() - INTERVAL '1 second' WHERE limit_key LIKE %s",
            key_prefix + '%')


class FixedWindowTests(DBTestCase):
    def test_allows_up_to_the_limit_then_refuses(self):
        results = [hit_fixed_window('t', 'ria', 3, 600) for _ in range(5)]
        self.assertEqual(results, [True, True, True, False, False])

    def test_people_and_scopes_are_counted_separately(self):
        for _ in range(3):
            hit_fixed_window('mail', 'ria', 3, 600)
        self.assertFalse(hit_fixed_window('mail', 'ria', 3, 600))
        self.assertTrue(hit_fixed_window('mail', 'tahm', 3, 600))
        self.assertTrue(hit_fixed_window('search', 'ria', 3, 600))

    def test_a_new_window_starts_once_the_old_one_has_run_out(self):
        for _ in range(4):
            hit_fixed_window('t', 'ria', 3, 600)
        expire()
        self.assertTrue(hit_fixed_window('t', 'ria', 3, 600))
        self.assertEqual(one('SELECT hits FROM rate_limit')['hits'], 1)

    def test_the_window_starts_at_the_first_action_and_does_not_slide(self):
        hit_fixed_window('t', 'ria', 5, 600)
        first = one('SELECT expires_at FROM rate_limit')['expires_at']
        hit_fixed_window('t', 'ria', 5, 600)
        self.assertEqual(one('SELECT expires_at FROM rate_limit')['expires_at'], first)

    def test_many_requests_at_the_same_moment_never_let_extra_ones_through(self):
        allowed, lock = [], threading.Lock()

        def work():
            for _ in range(10):
                ok = hit_fixed_window('race', 'ria', 12, 600)
                with lock:
                    allowed.append(ok)

        threads = [threading.Thread(target=work) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(allowed), 60)
        self.assertEqual(sum(allowed), 12)

    def test_the_key_does_not_contain_the_person_or_the_scope_in_clear(self):
        hit_fixed_window('mail_send', 'ria-secret-name', 3, 600)
        key = one('SELECT limit_key FROM rate_limit')['limit_key']
        self.assertNotIn('ria', key)
        self.assertNotIn('mail', key)
        self.assertLessEqual(len(key), 80)

    def test_old_finished_rows_are_cleaned_up_now_and_then(self):
        execute("INSERT INTO rate_limit VALUES ('old', 4, clock_timestamp() - INTERVAL '2 hours')")
        execute("INSERT INTO rate_limit VALUES ('recent', 4, clock_timestamp() - INTERVAL '5 minutes')")
        with mock.patch('apps.core.ratelimit.random.randrange', return_value=1):  # not this time
            hit_fixed_window('t', 'ria', 3, 600)
        self.assertEqual(q("SELECT 1 FROM rate_limit WHERE limit_key = 'old'") != [], True)
        with mock.patch('apps.core.ratelimit.random.randrange', return_value=0):  # cleanup time
            hit_fixed_window('t', 'ria', 3, 600)
        self.assertEqual(q("SELECT 1 FROM rate_limit WHERE limit_key = 'old'"), [])
        self.assertNotEqual(q("SELECT 1 FROM rate_limit WHERE limit_key = 'recent'"), [], 'still running: kept')


class FailureLimiterTests(DBTestCase):
    def limiter(self, who='ria', ip='1.2.3.4', limit=3, window=900):
        return RateLimiter('login', who, ip, limit, window)

    def test_locks_after_the_limit_and_says_how_long(self):
        limiter = self.limiter()
        for _ in range(2):
            limiter.register_failure()
        self.assertFalse(limiter.is_locked())
        limiter.register_failure()
        self.assertTrue(limiter.is_locked())
        self.assertIn(limiter.seconds_left(), range(895, 901))
        self.assertEqual(limiter.lock_message(), 'Too many failed attempts. Please try again in 15 minutes.')

    def test_seconds_left_is_zero_until_locked(self):
        limiter = self.limiter()
        limiter.register_failure()
        self.assertEqual(limiter.seconds_left(), 0)

    def test_the_username_is_not_case_sensitive_but_the_ip_matters(self):
        for _ in range(3):
            self.limiter('RIA').register_failure()
        self.assertTrue(self.limiter('ria').is_locked())
        self.assertFalse(self.limiter('ria', ip='9.9.9.9').is_locked())
        self.assertFalse(self.limiter('tahm').is_locked())

    def test_reset_forgets_the_failures(self):
        limiter = self.limiter()
        for _ in range(3):
            limiter.register_failure()
        limiter.reset()
        self.assertFalse(limiter.is_locked())
        self.assertEqual(q('SELECT 1 FROM rate_limit'), [])

    def test_the_lock_runs_out(self):
        limiter = self.limiter()
        for _ in range(3):
            limiter.register_failure()
        expire()
        self.assertFalse(limiter.is_locked())
        limiter.register_failure()  # starts again from one failure, not four
        self.assertEqual(one('SELECT hits FROM rate_limit')['hits'], 1)

    def test_every_new_failure_pushes_the_end_of_the_lock_further_away(self):
        limiter = self.limiter()
        limiter.register_failure()
        first = one('SELECT expires_at FROM rate_limit')['expires_at']
        limiter.register_failure()
        self.assertGreater(one('SELECT expires_at FROM rate_limit')['expires_at'], first)


class RateLimitUsesTheRequestConnectionTests(DBTestCase):
    def test_a_rate_limited_page_still_uses_exactly_one_connection(self):
        client = login(make_user('ria'))
        with CountConnections() as counter:
            response = client.get(reverse('core:search'), {'q': 'ri'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(counter.opened), 1)
        self.assertEqual(one('SELECT COUNT(*) AS n FROM rate_limit')['n'], 1)

    def test_a_wrong_password_uses_one_connection_and_is_counted(self):
        make_user('ria')
        with CountConnections() as counter:
            response = self.client.post('/login/', {'username': 'ria', 'password': 'wrong-password'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(counter.opened), 1)
        self.assertEqual(one('SELECT hits FROM rate_limit')['hits'], 1)

    def test_the_django_cache_is_no_longer_used_for_limits(self):
        client = login(make_user('ria'))
        client.get(reverse('core:search'), {'q': 'ri'})
        from django.db import connection
        with connection.cursor() as cur:
            cur.execute('SELECT COUNT(*) FROM django_cache')
            self.assertEqual(cur.fetchone()[0], 0)