"""Sprint 12: the dashboard's 30-day charts and the light / dark theme."""
import datetime
from pathlib import Path

from django.conf import settings
from django.test import Client
from django.urls import reverse

from apps.adminpanel import charts, repository
from apps.core.components import ADMIN_CHART_DAYS
from apps.core.utils import local_now
from tests.base import DBTestCase, execute, login, make_event, make_group, make_mail, make_user

ROOT = Path(settings.BASE_DIR)


def row(day, **values):
    return {'day': datetime.date(2026, 1, day), 'signups': 0, 'mails': 0, 'events': 0, 'reports': 0, **values}


class ChartMathTests(DBTestCase):
    def test_bars_are_scaled_to_the_busiest_day_and_empty_days_are_gaps(self):
        signups = charts.build_charts([row(1, signups=4), row(2), row(3, signups=2)])[0]
        self.assertEqual([(b['x'], b['y'], b['height']) for b in signups['bars']], [(0, 0, 100), (20, 50, 50)])
        self.assertEqual((signups['total'], signups['peak'], signups['width']), (6, 4, 30))

    def test_a_tiny_day_next_to_a_huge_one_is_still_visible(self):
        mails = charts.build_charts([row(1, mails=1000), row(2, mails=1)])[1]
        self.assertEqual(mails['bars'][1]['height'], 3)

    def test_nothing_at_all_draws_no_bars(self):
        for chart in charts.build_charts([row(1), row(2)]):
            self.assertEqual((chart['bars'], chart['total'], chart['peak']), ([], 0, 0))


class DailyActivityTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.today = local_now().date()
        self.admin = make_user('boss', is_admin=True)
        self.other = make_user('ria')

    def test_each_kind_is_counted_on_its_own_day(self):
        make_mail(self.admin, self.other, 'hi', 'there')
        make_mail(self.other, self.admin, 'yo', 'back')
        make_event(make_group('Hikers', creator=self.admin), self.admin, name='Picnic')
        rows = repository.daily_activity(self.today)
        self.assertEqual(len(rows), ADMIN_CHART_DAYS)
        self.assertEqual(rows[-1]['day'], self.today)
        last = rows[-1]
        self.assertEqual((last['signups'], last['mails'], last['events'], last['reports']), (2, 2, 1, 0))
        self.assertEqual(sum(r['mails'] for r in rows[:-1]), 0)

    def test_the_window_starts_on_the_first_day_shown(self):
        first = self.today - datetime.timedelta(days=ADMIN_CHART_DAYS - 1)
        for user, day in ((self.admin, first), (self.other, first - datetime.timedelta(days=1))):
            execute('UPDATE users SET created_at = %s::timestamp AT TIME ZONE %s WHERE userid = %s',
                    f'{day} 12:00:00', settings.TIME_ZONE, user['userid'])
        rows = repository.daily_activity(self.today)
        self.assertEqual(rows[0]['signups'], 1)
        self.assertEqual(sum(r['signups'] for r in rows), 1)

    def test_dashboard_shows_four_charts_without_inline_styles(self):
        client = login(self.admin)
        html = client.get(reverse('adminpanel:dashboard')).content.decode()
        self.assertEqual(html.count('<svg class="chart '), 4)
        self.assertIn('<rect x="', html)
        self.assertIn('Activity in the last 30 days', html)
        self.assertNotIn('style=', html)


class ThemeTests(DBTestCase):
    def test_theme_script_runs_before_the_stylesheet_and_is_not_deferred(self):
        html = Client().get(reverse('core:home')).content.decode()
        script = html.index('js/theme')
        self.assertLess(script, html.index('css/site'))
        tag = html[html.rindex('<script', 0, script):html.index('>', script)]
        self.assertNotIn('defer', tag)
        self.assertIn('data-theme-toggle hidden', html)

    def test_server_error_page_loads_the_theme_too(self):
        self.assertIn('js/theme.js', (ROOT / 'templates' / '500.html').read_text(encoding='utf-8'))

    def test_dark_theme_keeps_dark_text_on_the_light_accents(self):
        css = (ROOT / 'static' / 'css' / 'site.css').read_text(encoding='utf-8')
        block = css[css.index(':root[data-theme="dark"] {'):]
        block = block[:block.index('\n}')]
        for name in ('orange', 'green', 'purple', 'yellow'):
            self.assertIn(f'--on-{name}: var(--ink);', block)