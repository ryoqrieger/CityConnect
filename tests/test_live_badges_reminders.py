"""Sprint 10: live sidebar badges and event reminders."""
import re
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.management import call_command
from django.test import Client

from apps.core.components import BADGE_POLL_SECONDS, EVENT_REMINDER_HOURS, NOTIFICATION_TYPES
from apps.notifications.factory import notification_factory
from apps.notifications.reminders import send_event_reminders
from tests.base import (DBTestCase, apply_upgrades, execute, login, make_event, make_group, make_mail, make_user,
                        one, q)
from tests.test_request_connection import CountConnections

ROOT = Path(settings.BASE_DIR)
JS = (ROOT / 'static' / 'js' / 'badges.js').read_text(encoding='utf-8')
CSS = (ROOT / 'static' / 'css' / 'site.css').read_text(encoding='utf-8')
SCHEMA = (ROOT / 'schema' / 'schema.sql').read_text(encoding='utf-8')
UPGRADE = (ROOT / 'schema' / 'upgrade_sprint10.sql').read_text(encoding='utf-8')

EVENT_DAY = datetime(2031, 5, 20).date()   # the day every reminder test's event takes place, at 18:30


def request_from(sender, receiver):
    execute("INSERT INTO friendrequest (sender_id, receiver_id) VALUES (%s, %s)", sender['userid'], receiver['userid'])


def notify_row(user, kind='friend_request'):
    execute("INSERT INTO notification (recipient_id, notif_type, message) VALUES (%s, %s, 'x')", user['userid'], kind)


class BadgeEndpointTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me = make_user('mina')
        self.pal = make_user('pal')
        self.other = make_user('other')
        self.c = login(self.me)

    def test_guests_get_401_json(self):
        r = Client().get('/badges/')
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r['Content-Type'], 'application/json')

    def test_counts_start_at_zero(self):
        self.assertEqual(self.c.get('/badges/').json(), {'mail': 0, 'notifications': 0, 'requests': 0})

    def test_counts_are_correct(self):
        make_mail(self.pal, self.me)
        make_mail(self.other, self.me)
        make_mail(self.pal, self.me, is_read=True)
        make_mail(self.pal, self.me, receiver_binned_at=datetime(2030, 1, 1))
        notify_row(self.me)
        request_from(self.pal, self.me)
        request_from(self.me, self.other)                     # sent by me: not counted
        self.assertEqual(self.c.get('/badges/').json(), {'mail': 2, 'notifications': 1, 'requests': 1})

    def test_declined_requests_are_not_counted(self):
        request_from(self.pal, self.me)
        execute("UPDATE friendrequest SET status = 'declined'")
        self.assertEqual(self.c.get('/badges/').json()['requests'], 0)

    def test_other_peoples_counts_never_leak(self):
        make_mail(self.me, self.pal)
        notify_row(self.pal)
        request_from(self.me, self.pal)
        self.assertEqual(self.c.get('/badges/').json(), {'mail': 0, 'notifications': 0, 'requests': 0})

    def test_counts_move_with_the_data(self):
        self.assertEqual(self.c.get('/badges/').json()['mail'], 0)
        make_mail(self.pal, self.me)
        self.assertEqual(self.c.get('/badges/').json()['mail'], 1)

    def test_never_cached(self):
        self.assertIn('no-store', self.c.get('/badges/')['Cache-Control'])
        self.assertIn('no-store', Client().get('/badges/')['Cache-Control'])

    def test_get_only(self):
        self.assertEqual(self.c.post('/badges/').status_code, 405)

    def test_one_connection_and_nothing_written(self):
        before = one('SELECT COUNT(*) AS n FROM notification')['n']
        with CountConnections() as counter:
            self.c.get('/badges/')
        self.assertEqual(len(counter.opened), 1)
        self.assertEqual(one('SELECT COUNT(*) AS n FROM notification')['n'], before)

    def test_signed_out_everywhere_gets_401(self):
        self.c.post('/settings/sign-out-everywhere/')
        self.assertEqual(self.c.get('/badges/').status_code, 401)


class SidebarBadgeTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me = make_user('mina')
        self.pal = make_user('pal')
        self.c = login(self.me)

    def pill(self, html, key):
        return re.search(rf'<span data-badge="{key}"([^>]*)class="nav-badge">([^<]*)</span>', html)

    def test_every_pill_exists_and_is_hidden_at_zero(self):
        html = self.c.get('/dashboard/').content.decode()
        for key in ('mail', 'notifications', 'requests'):
            found = self.pill(html, key)
            self.assertIsNotNone(found, key)
            self.assertIn('hidden', found.group(1), key)
            self.assertEqual(found.group(2), '')

    def test_requests_pill_shows_the_count(self):
        request_from(self.pal, self.me)
        found = self.pill(self.c.get('/dashboard/').content.decode(), 'requests')
        self.assertEqual(found.group(2), '1')
        self.assertNotIn('hidden', found.group(1))

    def test_script_tag_carries_its_settings(self):
        html = self.c.get('/dashboard/').content.decode()
        self.assertRegex(html, r'<script src="[^"]*js/badges[^"]*\.js" data-url="/badges/" data-seconds="%d" defer>'
                         % BADGE_POLL_SECONDS)

    def test_guests_do_not_load_the_script(self):
        self.assertNotIn('badges', Client().get('/login/').content.decode())

    def test_no_inline_script_was_added(self):
        html = self.c.get('/dashboard/').content.decode()
        self.assertNotRegex(html, r'<script(?![^>]*\ssrc=)')

    def test_polling_script_is_careful(self):
        for needle in ('document.hidden', 'visibilitychange', 'status === 401', "'same-origin'", 'no-store',
                       'data-badge', 'busy || stopped || document.hidden'):
            self.assertIn(needle, JS, needle)
        self.assertNotIn('innerHTML', JS)

    def test_hidden_pills_really_hide(self):
        self.assertRegex(CSS, r'\.nav-badge\[hidden\]\s*\{\s*display:\s*none')

    def test_poll_pause_is_one_named_constant(self):
        self.assertEqual(BADGE_POLL_SECONDS, 60)


class ReminderFactoryTests(DBTestCase):
    def test_type_is_known_everywhere(self):
        self.assertIn('event_reminder', NOTIFICATION_TYPES)
        self.assertIn('event_reminder', notification_factory.types)
        self.assertIn("'event_reminder'", SCHEMA)
        self.assertIn("'event_reminder'", UPGRADE)

    def test_wording_and_link(self):
        n = notification_factory.create('event_reminder', 7, event_id=3, event_name='Picnic', when='today at 18:30')
        self.assertEqual(n.message, 'Reminder: "Picnic" starts today at 18:30.')
        self.assertEqual(n.url, '/events/3/')

    def test_long_names_are_shortened(self):
        n = notification_factory.create('event_reminder', 7, event_id=3, event_name='x' * 200, when='today at 09:00')
        self.assertLess(len(n.message), 120)

    def test_missing_detail_raises(self):
        with self.assertRaises(KeyError):
            notification_factory.create('event_reminder', 7, event_id=3)

    def test_database_accepts_the_type(self):
        user = make_user('x')
        notify_row(user, 'event_reminder')

    def test_notification_page_labels_it(self):
        user = make_user('x')
        notify_row(user, 'event_reminder')
        self.assertIn('Reminder', login(user).get('/notifications/').content.decode())


class ReminderTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.boss = make_user('boss')
        self.a, self.b = make_user('ann'), make_user('bob')
        self.gid = make_group('G', creator=self.boss, members=[self.a, self.b])
        self.eid = make_event(self.gid, self.boss, 'Picnic', going=[self.a, self.b])
        execute("UPDATE event SET event_date = %s, event_time = '18:30' WHERE event_id = %s", EVENT_DAY, self.eid)

    def at(self, hours_before):
        return datetime(2031, 5, 20, 18, 30) - timedelta(hours=hours_before)

    def reminders(self):
        return q("SELECT recipient_id, message, url FROM notification WHERE notif_type = 'event_reminder' "
                 "ORDER BY recipient_id")

    def test_everyone_going_is_reminded_once(self):
        self.assertEqual(send_event_reminders(self.at(10)), (1, 3))
        self.assertEqual([r['recipient_id'] for r in self.reminders()],
                         sorted([self.boss['userid'], self.a['userid'], self.b['userid']]))
        self.assertEqual(send_event_reminders(self.at(9)), (0, 0))
        self.assertEqual(len(self.reminders()), 3)

    def test_reminder_window_edges(self):
        self.assertEqual(send_event_reminders(self.at(EVENT_REMINDER_HOURS + 1)), (0, 0))
        self.assertEqual(send_event_reminders(self.at(EVENT_REMINDER_HOURS - 1)), (1, 3))

    def test_started_events_are_not_reminded(self):
        self.assertEqual(send_event_reminders(self.at(-1)), (0, 0))

    def test_claim_is_recorded(self):
        self.assertIsNone(one('SELECT reminders_sent_at FROM event')['reminders_sent_at'])
        send_event_reminders(self.at(5))
        self.assertIsNotNone(one('SELECT reminders_sent_at FROM event')['reminders_sent_at'])

    def test_link_and_wording(self):
        send_event_reminders(self.at(5))
        row = self.reminders()[0]
        self.assertEqual(row['url'], f'/events/{self.eid}/')
        self.assertEqual(row['message'], 'Reminder: "Picnic" starts today at 18:30.')

    def test_tomorrow_wording(self):
        send_event_reminders(self.at(20))
        self.assertIn('starts tomorrow at 18:30', self.reminders()[0]['message'])

    def test_people_who_left_are_not_reminded(self):
        execute('DELETE FROM event_participation WHERE userid = %s', self.a['userid'])
        send_event_reminders(self.at(5))
        self.assertNotIn(self.a['userid'], [r['recipient_id'] for r in self.reminders()])

    def test_an_already_claimed_event_is_skipped(self):
        execute('UPDATE event SET reminders_sent_at = NOW()')
        self.assertEqual(send_event_reminders(self.at(5)), (0, 0))

    def test_several_events_each_get_their_own_reminder(self):
        second = make_event(self.gid, self.boss, 'Second', going=[self.a])
        execute("UPDATE event SET event_date = %s, event_time = '20:00' WHERE event_id = %s", EVENT_DAY, second)
        self.assertEqual(send_event_reminders(self.at(5)), (2, 5))

    def test_failure_leaves_the_event_unclaimed_for_the_next_run(self):
        with mock.patch('apps.notifications.reminders.execute_values', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                send_event_reminders(self.at(5))
        self.assertIsNone(one('SELECT reminders_sent_at FROM event')['reminders_sent_at'])
        self.assertEqual(len(self.reminders()), 0)
        self.assertEqual(send_event_reminders(self.at(5)), (1, 3))

    def test_losing_the_race_for_an_event_sends_nothing(self):
        # another run claims the event after this run found it but before this run claimed it
        import contextlib
        from apps.core.db import db_cursor as real
        calls = []

        @contextlib.contextmanager
        def racing(*args, **kwargs):
            with real(*args, **kwargs) as cur:
                yield cur
            calls.append(1)
            if len(calls) == 1:
                execute('UPDATE event SET reminders_sent_at = NOW()')

        with mock.patch('apps.notifications.reminders.db_cursor', racing):
            self.assertEqual(send_event_reminders(self.at(5)), (0, 0))
        self.assertEqual(len(self.reminders()), 0)

    def test_two_runs_back_to_back_never_double_up(self):
        first = send_event_reminders(self.at(5))
        second = send_event_reminders(self.at(5))
        self.assertEqual((first[0], second[0]), (1, 0))

    def test_event_without_participants_is_claimed_quietly(self):
        execute('DELETE FROM event_participation')
        self.assertEqual(send_event_reminders(self.at(5)), (1, 0))

    def test_command_prints_a_summary(self):
        out = StringIO()
        with mock.patch('apps.notifications.reminders.local_now', return_value=self.at(5)):
            call_command('send_event_reminders', stdout=out)
        self.assertIn('Reminded 3 people about 1 events.', out.getvalue())

    def test_unread_reminders_show_in_the_badge(self):
        send_event_reminders(self.at(5))
        self.assertEqual(login(self.a).get('/badges/').json()['notifications'], 1)


class UpgradeFileTests(DBTestCase):
    def test_new_things_are_in_schema_and_upgrade(self):
        for text in (SCHEMA, UPGRADE):
            self.assertIn('reminders_sent_at', text)

    def test_upgrade_only_adds_and_is_safe_twice(self):
        body = re.sub(r'--.*', '', UPGRADE)
        for banned in ('TRUNCATE', 'DELETE FROM', 'DROP TABLE', 'DROP COLUMN', 'UPDATE '):
            self.assertNotIn(banned, body, banned)
        user = make_user('keeper')
        notify_row(user)
        apply_upgrades(UPGRADE, UPGRADE)
        self.assertEqual(one('SELECT COUNT(*) AS n FROM notification')['n'], 1)