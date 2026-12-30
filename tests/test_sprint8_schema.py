"""Speed upgrade: the upgrade file matches schema.sql, runs twice safely, and the rewritten SQL is still correct."""
import datetime
import os
import re
from pathlib import Path
from unittest import mock

from django.conf import settings

from apps.adminpanel import repository as admin_repo
from apps.core.components import ADMIN_CHART_DAYS, ADMIN_NEW_DAYS, DB_TABLES
from apps.core.db import db_cursor
from apps.core.search import search_people
from tests.base import DBTestCase, execute, make_user, one, q

SCHEMA_DIR = Path(settings.BASE_DIR) / 'schema'
SCHEMA = (SCHEMA_DIR / 'schema.sql').read_text(encoding='utf-8')
UPGRADE = (SCHEMA_DIR / 'upgrade_sprint8.sql').read_text(encoding='utf-8')
INDEX_NAMES = ('users_username_trgm_idx', 'users_email_trgm_idx', 'users_created_idx', 'grouppost_time_idx',
               'groupcomment_time_idx', 'user_rating_created_idx', 'rate_limit_expires_idx')


class UpgradeFileTests(DBTestCase):
    def test_every_index_in_the_upgrade_file_is_also_in_schema_sql(self):
        for name in INDEX_NAMES:
            self.assertIn(name, UPGRADE, name)
            self.assertRegex(SCHEMA, rf'CREATE INDEX {name}\b', name)

    def test_the_extension_and_table_are_in_both_files(self):
        for text in (SCHEMA, UPGRADE):
            self.assertIn('CREATE EXTENSION IF NOT EXISTS pg_trgm', text)
            self.assertRegex(text, r'CREATE TABLE (IF NOT EXISTS )?rate_limit')

    def test_upgrade_only_adds_things(self):
        body = re.sub(r'--.*', '', UPGRADE)
        for word in ('DROP', 'DELETE', 'TRUNCATE', 'UPDATE', 'ALTER'):
            self.assertNotRegex(body, rf'\b{word}\b', word)

    def test_running_the_upgrade_file_twice_changes_nothing_and_keeps_data(self):
        make_user('keeper')
        for _ in range(2):
            with db_cursor(commit=True) as cur:
                cur.execute(UPGRADE)
        self.assertEqual(one('SELECT COUNT(*) AS n FROM users')['n'], 1)
        found = {r['indexname'] for r in q("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")}
        for name in INDEX_NAMES:
            self.assertIn(name, found, name)

    def test_rate_limit_is_a_known_table(self):
        self.assertIn('rate_limit', DB_TABLES)
        self.assertTrue(one("SELECT to_regclass('public.rate_limit') AS t")['t'])


class SearchStillCorrectTests(DBTestCase):
    def test_people_found_by_name_city_and_neighborhood_without_duplicates(self):
        a = make_user('gulshan_guy')                     # name matches AND neighborhood is Gulshan
        b = make_user('plainname')                       # only the neighborhood (Gulshan) matches
        make_user('hidden_gulshan', is_restricted=True)
        viewer = make_user('viewer', neighborhood=4000, city=2)
        ids = [p['userid'] for p in search_people(viewer['userid'], 'gulshan', 20, 0)]
        self.assertEqual(sorted(ids), sorted([a['userid'], b['userid']]))
        self.assertEqual(len(ids), len(set(ids)))

    def test_city_match(self):
        a = make_user('someone')
        viewer = make_user('viewer', neighborhood=4000, city=2)
        ids = [p['userid'] for p in search_people(viewer['userid'], 'dhaka', 20, 0)]
        self.assertIn(a['userid'], ids)


class DayBoundaryTests(DBTestCase):
    """Sign-up counts use the site's local midnight (Asia/Dhaka), not the database server's."""

    def setUp(self):
        super().setUp()
        # Neon runs in UTC. Connect the same way here, so a mistake about the time zone cannot hide
        # behind a local database that happens to be set to Dhaka time.
        patcher = mock.patch.dict(os.environ, {'PGTZ': 'UTC'})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _today(self):
        return one("SELECT (now() AT TIME ZONE %s)::date AS d", settings.TIME_ZONE)['d']

    def _signup_at(self, name, local_text):
        user = make_user(name)
        execute("UPDATE users SET created_at = (%s::timestamp AT TIME ZONE %s) WHERE userid = %s",
                local_text, settings.TIME_ZONE, user['userid'])

    def test_new_users_window_starts_at_local_midnight(self):
        today = self._today()
        first_day = today - datetime.timedelta(days=ADMIN_NEW_DAYS - 1)
        before = first_day - datetime.timedelta(days=1)
        self._signup_at('just_in', f'{first_day} 00:00:00')
        self._signup_at('just_out', f'{before} 23:59:59')
        self.assertEqual(admin_repo.get_stats(today)['new_users'], 1)
        self.assertEqual(admin_repo.count_users('', 'new', today), 1)
        names = [u['username'] for u in admin_repo.list_users('', 'new', today, 50, 0)]
        self.assertIn('just_in', names)
        self.assertNotIn('just_out', names)

    def test_chart_puts_late_night_and_early_morning_on_the_right_days(self):
        today = self._today()
        yesterday = today - datetime.timedelta(days=1)
        self._signup_at('late', f'{yesterday} 23:59:59')
        self._signup_at('early', f'{today} 00:00:00')
        rows = {r['day']: r['signups'] for r in admin_repo.daily_activity(today)}
        self.assertEqual(rows[yesterday], 1)
        self.assertEqual(rows[today], 1)
        self.assertEqual(len(rows), ADMIN_CHART_DAYS)
        self.assertEqual(sum(rows.values()), 2)