"""Server-Timing header, slow-request log and the per-request numbers (Sprint 8)."""
import re
from unittest import mock

from django.test import override_settings
from django.urls import reverse

from apps.core import db
from apps.core.db import db_cursor
from tests.base import DBTestCase, login, make_user

HEADER = re.compile(
    r'^total;dur=(?P<total>\d+\.\d), db;dur=(?P<db>\d+\.\d);desc="(?P<queries>\d+) quer(?:y|ies)", '
    r'connect;dur=(?P<connect>\d+\.\d);desc="(?P<connections>\d+) connections?"$')


@override_settings(DEBUG=False)
class ServerTimingHeaderTests(DBTestCase):
    def test_site_admins_get_the_header(self):
        client = login(make_user('ria', is_admin=True))
        response = client.get(reverse('accounts:dashboard'))
        match = HEADER.match(response['Server-Timing'])
        self.assertIsNotNone(match, response['Server-Timing'])
        self.assertEqual(match['connections'], '1')
        self.assertGreaterEqual(int(match['queries']), 2)
        self.assertLessEqual(float(match['db']), float(match['total']))

    def test_ordinary_members_and_visitors_do_not(self):
        client = login(make_user('tahm'))
        self.assertNotIn('Server-Timing', client.get(reverse('accounts:dashboard')))
        self.assertNotIn('Server-Timing', self.client.get(reverse('core:about')))

    @override_settings(DEBUG=True)
    def test_while_debugging_everyone_gets_it(self):
        response = self.client.get(reverse('core:about'))
        match = HEADER.match(response['Server-Timing'])
        self.assertIsNotNone(match)
        self.assertEqual((match['queries'], match['connections']), ('0', '0'))

    def test_a_demoted_admin_stops_getting_it_at_once(self):
        from tests.base import execute
        admin = make_user('ria', is_admin=True)
        client = login(admin)
        self.assertIn('Server-Timing', client.get(reverse('accounts:dashboard')))
        execute('UPDATE users SET is_admin = FALSE WHERE userid = %s', admin['userid'])
        self.assertNotIn('Server-Timing', client.get(reverse('accounts:dashboard')))

    def test_the_query_count_matches_the_real_number_of_queries(self):
        client = login(make_user('ria', is_admin=True))
        executed = []
        real = db.TimedCursor.execute

        def spy(cursor, query, vars=None):
            executed.append(query)
            return real(cursor, query, vars)

        with mock.patch.object(db.TimedCursor, 'execute', spy):
            response = client.get(reverse('accounts:dashboard'))
        self.assertEqual(int(HEADER.match(response['Server-Timing'])['queries']), len(executed))


@override_settings(DEBUG=False)
class SlowRequestLogTests(DBTestCase):
    def test_a_slow_request_is_logged_with_its_database_numbers(self):
        client = login(make_user('ria'))
        with mock.patch('apps.core.middleware.SLOW_REQUEST_MS', 0):
            with self.assertLogs('apps.core.middleware', 'WARNING') as logs:
                client.get(reverse('accounts:dashboard'))
        line = logs.output[0]
        self.assertIn('Slow request: GET /dashboard/ -> 200', line)
        self.assertRegex(line, r'database \d+ ms in \d+ queries, connecting \d+ ms for 1 connection')

    def test_the_log_line_has_no_query_string(self):
        client = login(make_user('ria'))
        with mock.patch('apps.core.middleware.SLOW_REQUEST_MS', 0):
            with self.assertLogs('apps.core.middleware', 'WARNING') as logs:
                client.get(reverse('core:search'), {'q': 'private-words'})
        self.assertNotIn('private-words', logs.output[0])

    def test_a_fast_request_is_not_logged(self):
        client = login(make_user('ria'))
        with mock.patch('apps.core.middleware.SLOW_REQUEST_MS', 10 ** 9):
            with self.assertNoLogs('apps.core.middleware', 'WARNING'):
                client.get(reverse('accounts:dashboard'))


class RequestStatsTests(DBTestCase):
    def test_outside_a_request_there_are_no_numbers(self):
        self.assertIsNone(db.request_stats())

    def test_queries_and_connections_are_counted_inside_a_request(self):
        token = db.begin_request()
        try:
            for _ in range(3):
                with db_cursor() as cur:
                    cur.execute('SELECT 1 AS x')
            with db_cursor() as outer:
                outer.execute('SELECT 2 AS x')
                with db_cursor() as nested:  # its own connection
                    nested.execute('SELECT 3 AS x')
            stats = db.request_stats()
        finally:
            db.end_request(token)
        self.assertEqual((stats['queries'], stats['connections']), (5, 2))
        self.assertGreater(stats['query_ms'], 0)
        self.assertGreater(stats['connect_ms'], 0)

    def test_each_request_starts_from_zero(self):
        token = db.begin_request()
        with db_cursor() as cur:
            cur.execute('SELECT 1')
        db.end_request(token)
        token = db.begin_request()
        try:
            self.assertEqual(db.request_stats()['queries'], 0)
        finally:
            db.end_request(token)