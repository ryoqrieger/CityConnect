"""Sprint 10: event waitlist and the calendar download."""
import re
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.test import Client

from apps.core.components import DB_TABLES, EVENT_DEFAULT_MINUTES, NOTIFICATION_TYPES
from apps.events import repository
from apps.events.calendar_file import build_ics, escape, fold
from apps.notifications.factory import notification_factory
from tests.base import (PASSWORD, DBTestCase, apply_upgrades, execute, login, make_event, make_group, make_user,
                        one, q)
from tests.test_request_connection import CountConnections

ROOT = Path(settings.BASE_DIR)
SCHEMA = (ROOT / 'schema' / 'schema.sql').read_text(encoding='utf-8')
UPGRADE = (ROOT / 'schema' / 'upgrade_sprint10.sql').read_text(encoding='utf-8')


class Base(DBTestCase):
    def setUp(self):
        super().setUp()
        self.boss = make_user('boss')
        self.a, self.b, self.c3, self.d = (make_user(n) for n in ('ann', 'bob', 'cat', 'dan'))
        self.gid = make_group('G', creator=self.boss, members=[self.a, self.b, self.c3, self.d])
        # capacity 2: the boss and ann are going, so the event is full
        self.eid = make_event(self.gid, self.boss, 'Picnic', capacity=2, going=[self.a])
        self.clients = {u['username']: login(u) for u in (self.boss, self.a, self.b, self.c3, self.d)}

    def post(self, who, path):
        return self.clients[who].post(f'/events/{self.eid}/{path}/')

    def waitlist(self):
        return [r['username'] for r in q("""SELECT u.username FROM event_waitlist w JOIN users u ON u.userid = w.userid
                                            WHERE w.event_id = %s ORDER BY w.joined_at, w.userid""", self.eid)]

    def going(self):
        return sorted(r['username'] for r in q("""SELECT u.username FROM event_participation p
                                                  JOIN users u ON u.userid = p.userid WHERE p.event_id = %s""", self.eid))

    def promos(self, user):
        return q("SELECT message, url FROM notification WHERE notif_type = 'waitlist_promoted' AND recipient_id = %s",
                 user['userid'])


class WaitlistJoinTests(Base):
    def test_full_event_offers_the_waitlist_not_the_join_button(self):
        html = self.clients['bob'].get(f'/events/{self.eid}/').content.decode()
        self.assertIn('Join the waitlist', html)
        self.assertNotIn("I'm going", html)

    def test_event_with_room_offers_join(self):
        eid = make_event(self.gid, self.boss, 'Roomy', capacity=5)
        html = self.clients['bob'].get(f'/events/{eid}/').content.decode()
        self.assertIn("I'm going", html)
        self.assertNotIn('Join the waitlist', html)

    def test_joining_puts_you_on_the_list(self):
        self.post('bob', 'waitlist/join')
        self.assertEqual(self.waitlist(), ['bob'])
        self.assertEqual(self.going(), ['ann', 'boss'])

    def test_joining_twice_does_not_duplicate(self):
        self.post('bob', 'waitlist/join')
        self.post('bob', 'waitlist/join')
        self.assertEqual(self.waitlist(), ['bob'])

    def test_place_in_line_is_shown(self):
        for who in ('bob', 'cat', 'dan'):
            self.post(who, 'waitlist/join')
            execute("UPDATE event_waitlist SET joined_at = NOW() + (%s || ' seconds')::interval WHERE userid = "
                    "(SELECT userid FROM users WHERE username = %s)", str({'bob': 1, 'cat': 2, 'dan': 3}[who]), who)
        for who, place in (('bob', 1), ('cat', 2), ('dan', 3)):
            html = self.clients[who].get(f'/events/{self.eid}/').content.decode()
            self.assertIn(f'you are number {place}', html, who)
            self.assertIn('3 waiting', html)

    def test_people_who_left_the_group_are_not_counted_in_line(self):
        for i, who in enumerate((self.b, self.c3)):
            execute('INSERT INTO event_waitlist (userid, event_id, joined_at) VALUES (%s, %s, NOW() + (%s || '
                    "' seconds')::interval)", who['userid'], self.eid, str(i))
        execute('DELETE FROM user_group WHERE userid = %s AND group_id = %s', self.b['userid'], self.gid)
        html = self.clients['cat'].get(f'/events/{self.eid}/').content.decode()
        self.assertIn('you are number 1', html)
        self.assertIn('1 waiting', html)

    def test_a_free_place_means_join_directly(self):
        eid = make_event(self.gid, self.boss, 'Roomy', capacity=5)
        self.clients['bob'].post(f'/events/{eid}/waitlist/join/')
        self.assertEqual(one('SELECT COUNT(*) AS n FROM event_waitlist')['n'], 0)

    def test_unlimited_events_have_no_waitlist(self):
        eid = make_event(self.gid, self.boss, 'Open')
        self.clients['bob'].post(f'/events/{eid}/waitlist/join/')
        self.assertEqual(one('SELECT COUNT(*) AS n FROM event_waitlist')['n'], 0)

    def test_people_already_going_cannot_wait(self):
        self.post('ann', 'waitlist/join')
        self.assertEqual(self.waitlist(), [])

    def test_past_events_have_no_waitlist(self):
        eid = make_event(self.gid, self.boss, 'Old', days=-2, capacity=1)
        self.clients['bob'].post(f'/events/{eid}/waitlist/join/')
        self.assertEqual(one('SELECT COUNT(*) AS n FROM event_waitlist')['n'], 0)

    def test_only_group_members_can_wait(self):
        outsider = make_user('out')
        c = login(outsider)
        c.post(f'/events/{self.eid}/waitlist/join/')
        self.assertEqual(self.waitlist(), [])

    def test_private_events_do_not_exist_for_outsiders(self):
        gid = make_group('Secret', private=True, creator=self.boss, members=[self.a])
        eid = make_event(gid, self.boss, 'Hidden', capacity=1)
        r = self.clients['bob'].post(f'/events/{eid}/waitlist/join/')
        self.assertEqual(r.status_code, 404)

    def test_missing_event_is_a_404(self):
        self.assertEqual(self.clients['bob'].post('/events/99999/waitlist/join/').status_code, 404)

    def test_leaving_the_list(self):
        self.post('bob', 'waitlist/join')
        self.post('bob', 'waitlist/leave')
        self.assertEqual(self.waitlist(), [])

    def test_leaving_when_not_waiting_is_harmless(self):
        r = self.post('bob', 'waitlist/leave')
        self.assertEqual(r.status_code, 302)

    def test_get_is_refused_and_login_needed(self):
        for path in ('waitlist/join/', 'waitlist/leave/'):
            self.assertEqual(self.clients['bob'].get(f'/events/{self.eid}/{path}').status_code, 405)
            self.assertEqual(Client().post(f'/events/{self.eid}/{path}').status_code, 302)

    def test_detail_page_uses_one_connection(self):
        with CountConnections() as counter:
            self.clients['bob'].get(f'/events/{self.eid}/')
        self.assertEqual(len(counter.opened), 1)


class PromotionTests(Base):
    def setUp(self):
        super().setUp()
        for i, who in enumerate(('bob', 'cat', 'dan')):
            self.post(who, 'waitlist/join')
            execute("UPDATE event_waitlist SET joined_at = NOW() + (%s || ' seconds')::interval WHERE userid = %s",
                    str(i), {'bob': self.b, 'cat': self.c3, 'dan': self.d}[who]['userid'])

    def test_a_place_goes_to_the_first_in_line(self):
        self.post('ann', 'leave')
        self.assertEqual(self.going(), ['bob', 'boss'])
        self.assertEqual(self.waitlist(), ['cat', 'dan'])

    def test_the_promoted_person_is_told_and_nobody_else(self):
        self.post('ann', 'leave')
        notes = self.promos(self.b)
        self.assertEqual(len(notes), 1)
        self.assertIn('Picnic', notes[0]['message'])
        self.assertEqual(notes[0]['url'], f'/events/{self.eid}/')
        self.assertEqual(self.promos(self.c3), [])
        self.assertEqual(self.promos(self.a), [])

    def test_the_event_never_goes_over_its_capacity(self):
        self.post('ann', 'leave')
        self.post('ann', 'leave')
        self.assertEqual(len(self.going()), 2)

    def test_next_leaver_promotes_next_person(self):
        self.post('ann', 'leave')
        self.post('bob', 'leave')
        self.assertEqual(self.going(), ['boss', 'cat'])
        self.assertEqual(self.waitlist(), ['dan'])

    def test_order_is_by_when_you_joined_not_by_name(self):
        execute("UPDATE event_waitlist SET joined_at = NOW() - INTERVAL '1 hour' WHERE userid = %s", self.d['userid'])
        self.post('ann', 'leave')
        self.assertEqual(self.going(), ['boss', 'dan'])

    def test_someone_who_left_the_group_is_skipped_and_dropped(self):
        execute('DELETE FROM user_group WHERE userid = %s AND group_id = %s', self.b['userid'], self.gid)
        self.post('ann', 'leave')
        self.assertEqual(self.going(), ['boss', 'cat'])
        self.assertEqual(self.waitlist(), ['dan'])

    def test_empty_list_changes_nothing(self):
        execute('DELETE FROM event_waitlist')
        self.post('ann', 'leave')
        self.assertEqual(self.going(), ['boss'])

    def test_raising_the_capacity_moves_people_up(self):
        r = self.clients['boss'].post(f'/events/{self.eid}/edit/', self.form(capacity=4))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.going(), ['ann', 'bob', 'boss', 'cat'])
        self.assertEqual(self.waitlist(), ['dan'])
        self.assertEqual(len(self.promos(self.b)), 1)
        self.assertEqual(len(self.promos(self.c3)), 1)

    def test_making_it_unlimited_moves_everybody_up(self):
        self.clients['boss'].post(f'/events/{self.eid}/edit/', self.form(capacity=''))
        self.assertEqual(self.waitlist(), [])
        self.assertEqual(len(self.going()), 5)

    def test_editing_without_new_places_promotes_nobody(self):
        self.clients['boss'].post(f'/events/{self.eid}/edit/', self.form(capacity=2))
        self.assertEqual(self.waitlist(), ['bob', 'cat', 'dan'])

    def test_deleting_an_attendees_account_promotes_the_next_person(self):
        from apps.accounts import account_repository
        from apps.core.utils import local_now
        result = account_repository.delete_account(self.a['userid'], local_now())
        self.assertEqual(self.going(), ['bob', 'boss'])
        self.assertEqual(result['promoted'], [{'event_id': self.eid, 'event_name': 'Picnic',
                                               'user_ids': [self.b['userid']]}])

    def test_the_account_page_flow_tells_the_promoted_person(self):
        self.clients['ann'].post('/settings/delete/', {'username': 'ann', 'password': PASSWORD})
        self.assertEqual(self.going(), ['bob', 'boss'])
        self.assertEqual(len(self.promos(self.b)), 1)

    def test_deleting_the_organiser_removes_the_event_and_the_list(self):
        make_user('spare', is_admin=True)
        self.clients['boss'].post('/settings/delete/', {'username': 'boss', 'password': PASSWORD})
        self.assertEqual(one('SELECT COUNT(*) AS n FROM event_waitlist')['n'], 0)
        self.assertEqual(one('SELECT COUNT(*) AS n FROM notification WHERE notif_type = %s', 'waitlist_promoted')['n'], 0)

    def test_deleting_a_waiting_persons_account_removes_their_row(self):
        self.clients['bob'].post('/settings/delete/', {'username': 'bob', 'password': PASSWORD})
        self.assertEqual(self.waitlist(), ['cat', 'dan'])

    def test_deleting_the_event_removes_the_list(self):
        self.clients['boss'].post(f'/events/{self.eid}/delete/')
        self.assertEqual(one('SELECT COUNT(*) AS n FROM event_waitlist')['n'], 0)

    def test_joining_directly_clears_your_waitlist_row(self):
        execute('UPDATE event SET capacity = 10')
        self.post('bob', 'join')
        self.assertEqual(self.waitlist(), ['cat', 'dan'])

    def test_promote_is_safe_to_call_twice(self):
        from apps.core.db import db_cursor
        execute('DELETE FROM event_participation WHERE userid = %s', self.a['userid'])
        with db_cursor(commit=True) as cur:
            first = repository.promote_waiting(cur, self.eid)
            second = repository.promote_waiting(cur, self.eid)
        self.assertEqual((len(first), second), (1, []))

    def test_someone_already_going_on_the_list_is_cleaned_out_without_wasting_a_place(self):
        execute('INSERT INTO event_participation (userid, event_id) VALUES (%s, %s)', self.b['userid'], self.eid)
        execute('UPDATE event SET capacity = 3')
        self.post('ann', 'leave')                       # one seat free (3 - 2): bob is already going, so cat gets it
        self.assertEqual(self.going(), ['bob', 'boss', 'cat'])

    def form(self, capacity):
        return {'event_name': 'Picnic', 'event_description': '', 'event_date': '2031-05-20', 'event_time': '18:30',
                'city': '', 'neighborhood': '', 'capacity': capacity}


class WaitlistDataTests(Base):
    def test_my_data_download_includes_my_waitlist(self):
        self.post('bob', 'waitlist/join')
        text = self.clients['bob'].post('/settings/download/').content.decode()
        self.assertIn('event_waitlists', text)
        self.assertIn('Picnic', text)


class CalendarTests(Base):
    def ics(self, who='bob', eid=None):
        return self.clients[who].get(f'/events/{eid or self.eid}/calendar.ics')

    def test_it_is_a_calendar_attachment(self):
        r = self.ics()
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r['Content-Type'].startswith('text/calendar'))
        self.assertIn(f'cityconnect-event-{self.eid}.ics', r['Content-Disposition'])
        self.assertIn('attachment', r['Content-Disposition'])
        self.assertIn('no-store', r['Cache-Control'])

    def test_it_is_well_formed(self):
        body = self.ics().content.decode()
        self.assertTrue(body.startswith('BEGIN:VCALENDAR\r\nVERSION:2.0\r\n'))
        self.assertTrue(body.endswith('END:VEVENT\r\nEND:VCALENDAR\r\n'))
        self.assertNotRegex(body, r'(?<!\r)\n')
        for field in ('PRODID:', 'UID:event-%d@cityconnect' % self.eid, 'DTSTAMP:', 'SUMMARY:Picnic', 'URL:http'):
            self.assertIn(field, body, field)

    def test_start_and_end_times(self):
        row = one('SELECT event_date FROM event WHERE event_id = %s', self.eid)
        day = row['event_date'].strftime('%Y%m%d')
        body = self.ics().content.decode()
        self.assertIn(f'DTSTART:{day}T183000\r\n', body)
        self.assertIn(f'DTEND:{day}T193000\r\n', body)
        self.assertEqual(EVENT_DEFAULT_MINUTES, 60)

    def test_url_points_at_the_event_page(self):
        self.assertIn(f'/events/{self.eid}/\r\n', self.ics().content.decode())

    def test_location_and_description(self):
        execute("UPDATE event SET event_description = 'Bring snacks, drinks; and a blanket', city_code = c.city_code "
                "FROM city c WHERE c.city_name = 'Dhaka' AND event_id = %s", self.eid)
        body = self.ics().content.decode().replace('\r\n ', '')      # unfold long lines before reading them
        self.assertIn('LOCATION:Dhaka', body)
        self.assertIn('Bring snacks\\, drinks\\; and a blanket', body)
        self.assertIn('Hosted by G on CityConnect.', body)

    def test_no_location_line_without_a_place(self):
        self.assertNotIn('LOCATION', self.ics().content.decode())

    def test_everyone_who_can_see_the_event_can_download_it(self):
        self.assertEqual(self.ics('bob').status_code, 200)       # not going, just a group member

    def test_guests_are_sent_to_login(self):
        self.assertEqual(Client().get(f'/events/{self.eid}/calendar.ics').status_code, 302)

    def test_private_events_stay_private(self):
        gid = make_group('Secret', private=True, creator=self.boss, members=[self.a])
        eid = make_event(gid, self.boss, 'Hidden')
        self.assertEqual(self.ics('bob', eid).status_code, 404)

    def test_missing_event(self):
        self.assertEqual(self.ics(eid=99999).status_code, 404)

    def test_post_is_refused(self):
        self.assertEqual(self.clients['bob'].post(f'/events/{self.eid}/calendar.ics').status_code, 405)

    def test_link_shown_for_upcoming_events_only(self):
        self.assertIn(f'/events/{self.eid}/calendar.ics', self.clients['bob'].get(f'/events/{self.eid}/').content.decode())
        old = make_event(self.gid, self.boss, 'Old', days=-2)
        self.assertNotIn('calendar.ics', self.clients['bob'].get(f'/events/{old}/').content.decode())

    def test_one_connection_and_nothing_written(self):
        before = one('SELECT COUNT(*) AS n FROM event_participation')['n']
        with CountConnections() as counter:
            self.ics()
        self.assertEqual(len(counter.opened), 1)
        self.assertEqual(one('SELECT COUNT(*) AS n FROM event_participation')['n'], before)

    def test_long_unicode_names_are_folded_on_character_boundaries(self):
        execute('UPDATE event SET event_name = %s', 'Café ☕ ' * 14)
        raw = self.ics().content
        for line in raw.decode('utf-8').split('\r\n'):
            self.assertLessEqual(len(line.encode('utf-8')), 75, line)
        unfolded = raw.decode('utf-8').replace('\r\n ', '')
        self.assertIn('SUMMARY:' + ('Café ☕ ' * 14).replace(',', ''), unfolded)


class CalendarUnitTests(DBTestCase):
    def test_escape(self):
        self.assertEqual(escape('a,b;c\\d\ne'), 'a\\,b\\;c\\\\d\\ne')
        self.assertEqual(escape('line1\r\nline2'), 'line1\\nline2')
        self.assertEqual(escape(None), '')

    def test_fold_short_line_is_untouched(self):
        self.assertEqual(fold('SUMMARY:short'), 'SUMMARY:short')

    def test_fold_long_line(self):
        folded = fold('X' * 200)
        parts = folded.split('\r\n')
        self.assertGreater(len(parts), 2)
        self.assertTrue(all(p.startswith(' ') for p in parts[1:]))
        self.assertTrue(all(len(p.encode()) <= 75 for p in parts))
        self.assertEqual(folded.replace('\r\n ', ''), 'X' * 200)

    def test_build_uses_the_clock_it_is_given(self):
        event = {'event_id': 1, 'event_name': 'N', 'event_description': '', 'event_date': datetime(2031, 1, 2).date(),
                 'event_time': datetime(2031, 1, 2, 9, 5).time(), 'group_name': 'G'}
        text = build_ics(event, 'http://x/e/1/', datetime(2030, 12, 31, 8, 0, 0))
        self.assertIn('DTSTAMP:20301231T080000Z', text)
        self.assertIn('DTSTART:20310102T090500', text)


class SchemaAndFactoryTests(DBTestCase):
    def test_table_and_type_are_known_everywhere(self):
        self.assertIn('event_waitlist', DB_TABLES)
        self.assertIn('waitlist_promoted', NOTIFICATION_TYPES)
        self.assertIn('waitlist_promoted', notification_factory.types)
        for text in (SCHEMA, UPGRADE):
            self.assertIn('event_waitlist', text)
            self.assertIn("'waitlist_promoted'", text)

    def test_wording_and_link(self):
        n = notification_factory.create('waitlist_promoted', 4, event_id=9, event_name='Picnic')
        self.assertEqual(n.message, 'A place opened up: you are now going to "Picnic".')
        self.assertEqual(n.url, '/events/9/')

    def test_notification_page_label(self):
        user = make_user('x')
        execute("INSERT INTO notification (recipient_id, notif_type, message) VALUES (%s, 'waitlist_promoted', 'x')",
                user['userid'])
        self.assertIn('Waitlist', login(user).get('/notifications/').content.decode())

    def test_upgrade_still_only_adds_and_is_safe_twice(self):
        body = re.sub(r'--.*', '', UPGRADE).replace('ON DELETE CASCADE', '')
        for banned in ('TRUNCATE', 'DELETE FROM', 'DROP TABLE', 'DROP COLUMN', 'UPDATE '):
            self.assertNotIn(banned, body, banned)
        gid = make_group('G', creator=make_user('boss'))
        eid = make_event(gid, make_user('x'), capacity=1)
        execute('INSERT INTO event_waitlist (userid, event_id) VALUES (%s, %s)',
                one('SELECT userid FROM users LIMIT 1')['userid'], eid)
        apply_upgrades(UPGRADE, UPGRADE)
        self.assertEqual(one('SELECT COUNT(*) AS n FROM event_waitlist')['n'], 1)