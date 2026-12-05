"""Events: creating, joining with limited places, editing, deleting and who sees what."""
import re
import threading
from unittest import mock
from datetime import timedelta

from django.core.cache import cache
from django.test import Client

from apps.core.utils import local_now
from apps.events import repository
from tests.base import (CITY_A, CITY_B, DBTestCase, NB_A, NB_B, login, make_event, make_group, make_user, one, q)


def day(offset):
    return (local_now() + timedelta(days=offset)).strftime('%Y-%m-%d')


def form(**over):
    data = {'event_name': 'Test Meetup', 'event_description': 'desc\nline2', 'event_date': day(3), 'event_time': '18:30',
            'city': str(CITY_A), 'neighborhood': str(NB_A), 'capacity': '5'}
    data.update(over)
    return data


def going(event_id):
    return one('SELECT COUNT(*) AS n FROM event_participation WHERE event_id = %s', event_id)['n']


def is_going(user, event_id):
    return one('SELECT 1 AS x FROM event_participation WHERE userid = %s AND event_id = %s',
               user['userid'], event_id) is not None


class EventTestCase(DBTestCase):
    def setUp(self):
        super().setUp()
        self.boss = make_user('boss')
        self.members = [make_user(f'mem{i}') for i in range(4)]
        self.out = make_user('out')
        self.pub = make_group('Pub', creator=self.boss, members=self.members)
        self.priv = make_group('Priv', private=True, creator=self.boss, members=self.members[:1])
        self.bc, self.mc, self.oc = login(self.boss), login(self.members[0]), login(self.out)


class AccessAndCreateTests(EventTestCase):
    def test_login_needed_and_actions_need_post(self):
        e = make_event(self.pub, self.boss)
        for url in ('/events/', f'/events/new/{self.pub}/', f'/events/{e}/', f'/events/{e}/edit/'):
            self.assertEqual(Client().get(url).status_code, 302, url)
        for action in ('delete', 'join', 'leave'):
            self.assertEqual(self.bc.get(f'/events/{e}/{action}/').status_code, 405, action)
            self.assertEqual(Client().post(f'/events/{e}/{action}/').status_code, 302, action)

    def test_only_group_admins_can_create(self):
        before = one('SELECT COUNT(*) AS n FROM event')['n']
        self.assertEqual(self.mc.get(f'/events/new/{self.pub}/').status_code, 302)
        for client, group in ((self.mc, self.pub), (self.oc, self.pub), (self.oc, self.priv)):
            client.post(f'/events/new/{group}/', form())
        self.assertEqual(one('SELECT COUNT(*) AS n FROM event')['n'], before)
        self.assertEqual(self.bc.get(f'/events/new/{self.pub}/').status_code, 200)

    def test_validation(self):
        today = local_now()
        cases = [({'event_name': '  '}, 'Please give the event a name'), ({'event_name': 'x' * 101}, 'at most 100'),
                 ({'event_date': day(-1)}, 'must be in the future'), ({'event_date': '2026-13-45'}, 'valid date'),
                 ({'event_time': ''}, 'choose a time'), ({'event_time': '25:99'}, 'valid time'),
                 ({'capacity': '0'}, 'at least 1'), ({'capacity': '10001'}, 'At most 10000'),
                 ({'capacity': 'abc'}, 'whole number'), ({'city': '', 'neighborhood': str(NB_A)}, 'choose a city first'),
                 ({'neighborhood': str(NB_B)}, None), ({'event_description': 'd' * 1001}, None)]
        if today.hour * 60 + today.minute > 10:
            cases.append(({'event_date': today.strftime('%Y-%m-%d'),
                           'event_time': (today - timedelta(minutes=5)).strftime('%H:%M')}, 'must be in the future'))
        for over, text in cases:
            r = self.bc.post(f'/events/new/{self.pub}/', form(**over))
            self.assertEqual(r.status_code, 200, over)
            if text:
                self.assertIn(text, r.content.decode(), over)
        self.assertEqual(one('SELECT COUNT(*) AS n FROM event')['n'], 0)

    def test_a_valid_event_is_stored_and_the_creator_is_going(self):
        r = self.bc.post(f'/events/new/{self.pub}/', form())
        e = one('SELECT * FROM event')
        self.assertEqual((r.status_code, r['Location']), (302, f'/events/{e["event_id"]}/'))
        self.assertEqual((e['event_name'], e['group_id'], e['creator_id'], e['capacity'], e['city_code'], e['postal_code']),
                         ('Test Meetup', self.pub, self.boss['userid'], 5, CITY_A, NB_A))
        self.assertEqual(str(e['event_time']), '18:30:00')
        self.assertTrue(is_going(self.boss, e['event_id']))

    def test_every_other_member_is_notified_once(self):
        self.bc.post(f'/events/new/{self.pub}/', form())
        e = one('SELECT event_id FROM event')['event_id']
        got = q("SELECT recipient_id, message FROM notification WHERE notif_type = 'event_created' AND url = %s", f'/events/{e}/')
        self.assertEqual(sorted(n['recipient_id'] for n in got), sorted(m['userid'] for m in self.members))
        self.assertTrue(all(n['message'] == 'New event in Pub: Test Meetup' for n in got))
        nid = one("SELECT notification_id FROM notification WHERE recipient_id = %s", self.members[0]['userid'])['notification_id']
        self.assertEqual(self.mc.post(f'/notifications/{nid}/open/')['Location'], f'/events/{e}/')

    def test_place_and_capacity_are_optional(self):
        self.bc.post(f'/events/new/{self.pub}/', form(city='', neighborhood='', capacity=''))
        e = one('SELECT * FROM event')
        self.assertEqual((e['city_code'], e['postal_code'], e['capacity']), (None, None, None))

    @mock.patch('apps.events.views.EVENT_CREATE_RATE_WINDOW', 10 ** 7)  # a window that cannot roll over mid-test, even on a slow computer
    def test_creating_is_limited_to_five_a_minute(self):
        cache.clear()
        codes = [self.bc.post(f'/events/new/{self.pub}/', form(event_name=f'R{i}')).status_code for i in range(6)]
        self.assertEqual(codes, [302] * 5 + [200])


class DetailAndJoinTests(EventTestCase):
    def setUp(self):
        super().setUp()
        self.e = make_event(self.pub, self.boss, 'Picnic', capacity=3)

    def test_what_each_person_sees(self):
        member = self.mc.get(f'/events/{self.e}/').content.decode()
        self.assertIn("I'm going", member)
        self.assertNotIn('Edit event', member)
        admin = self.bc.get(f'/events/{self.e}/').content.decode()
        self.assertIn('Edit event', admin)
        self.assertIn('You are going', admin)
        outsider = self.oc.get(f'/events/{self.e}/').content.decode()
        self.assertIn('Join the group to take part', outsider)
        self.assertNotIn("I'm going", outsider)
        self.assertEqual(self.bc.get('/events/99999999/').status_code, 404)

    def test_join_leave_and_rules(self):
        m = self.members[0]
        r = self.mc.post(f'/events/{self.e}/join/', {'next': f'/events/{self.e}/'})
        self.assertEqual(r['Location'], f'/events/{self.e}/')
        self.mc.post(f'/events/{self.e}/join/')
        self.assertEqual(going(self.e), 2)
        self.oc.post(f'/events/{self.e}/join/')
        self.assertFalse(is_going(self.out, self.e), 'only group members can join')
        self.mc.post(f'/events/{self.e}/leave/')
        self.assertFalse(is_going(m, self.e))
        self.mc.post(f'/events/{self.e}/leave/')
        self.assertEqual(self.mc.post(f'/events/{self.e}/join/', {'next': 'https://evil.example'})['Location'], '/events/')
        self.assertEqual(self.mc.post('/events/99999999/join/').status_code, 302)

    def test_a_full_event_cannot_be_joined(self):
        self.mc.post(f'/events/{self.e}/join/')
        login(self.members[1]).post(f'/events/{self.e}/join/')
        c = login(self.members[2])
        html = c.get(f'/events/{self.e}/').content.decode()
        self.assertIn('Full', html)
        self.assertNotIn("I'm going", html)
        c.post(f'/events/{self.e}/join/')
        self.assertEqual(going(self.e), 3)
        login(self.members[1]).post(f'/events/{self.e}/leave/')
        c.post(f'/events/{self.e}/join/')
        self.assertTrue(is_going(self.members[2], self.e), 'a freed place can be taken')

    def test_the_last_place_goes_to_exactly_one_of_eight_racers(self):
        execute = __import__('tests.base', fromlist=['execute']).execute
        execute('UPDATE event SET capacity = 2 WHERE event_id = %s', self.e)
        more = [make_user(f'racer{i}') for i in range(8)]
        for u in more:
            execute("INSERT INTO user_group (userid, group_id) VALUES (%s, %s)", u['userid'], self.pub)
        now = local_now()
        threads = [threading.Thread(target=lambda u=u: repository.join_event(u['userid'], now, self.e)) for u in more]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(going(self.e), 2)

    def test_private_group_events_are_for_members_only(self):
        pe = make_event(self.priv, self.boss, 'Secret')
        self.assertEqual(self.oc.get(f'/events/{pe}/').status_code, 404)
        self.oc.post(f'/events/{pe}/join/')
        self.assertFalse(is_going(self.out, pe))
        self.assertNotIn('Secret', self.oc.get('/events/').content.decode())
        self.assertIn('Secret', self.mc.get('/events/').content.decode())
        self.assertEqual(login(self.members[1]).get(f'/events/{pe}/').status_code, 404)


class EditDeleteTests(EventTestCase):
    def setUp(self):
        super().setUp()
        self.e = make_event(self.pub, self.boss, 'Picnic', capacity=3, going=[self.members[0], self.members[1]])

    def name(self):
        return one('SELECT event_name FROM event WHERE event_id = %s', self.e)['event_name']

    def test_members_and_outsiders_cannot_edit_or_delete(self):
        self.assertEqual(self.mc.get(f'/events/{self.e}/edit/').status_code, 302)
        self.mc.post(f'/events/{self.e}/edit/', form(event_name='Hacked'))
        self.oc.post(f'/events/{self.e}/edit/', form(event_name='Hacked'))
        self.mc.post(f'/events/{self.e}/delete/')
        self.assertEqual(self.name(), 'Picnic')

    def test_admin_edit_prefills_and_applies(self):
        html = self.bc.get(f'/events/{self.e}/edit/').content.decode()
        self.assertIn('value="Picnic"', html)
        self.assertIn('value="18:30"', html)
        r = self.bc.post(f'/events/{self.e}/edit/', form(event_name='Renamed', event_date=day(4), capacity='4'))
        row = one('SELECT * FROM event WHERE event_id = %s', self.e)
        self.assertEqual((r.status_code, row['event_name'], str(row['event_date']), row['capacity']), (302, 'Renamed', day(4), 4))
        self.bc.post(f'/events/{self.e}/edit/', form(event_name='Renamed', capacity=''))
        self.assertIsNone(one('SELECT capacity FROM event WHERE event_id = %s', self.e)['capacity'])

    def test_capacity_cannot_drop_below_the_number_going(self):
        r = self.bc.post(f'/events/{self.e}/edit/', form(capacity='1'))
        self.assertIn('already going', r.content.decode())
        self.assertEqual(one('SELECT capacity FROM event WHERE event_id = %s', self.e)['capacity'], 3)

    def test_an_event_cannot_be_moved_into_the_past(self):
        r = self.bc.post(f'/events/{self.e}/edit/', form(event_date=day(-2)))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(str(one('SELECT event_date FROM event WHERE event_id = %s', self.e)['event_date']), day(3))

    def test_the_creator_keeps_control_after_losing_admin_rights(self):
        from tests.base import execute
        execute("UPDATE user_group SET role = 'admin' WHERE userid = %s AND group_id = %s", self.members[1]['userid'], self.pub)
        c = login(self.members[1])
        c.post(f'/events/new/{self.pub}/', form(event_name='By m1'))
        mine = one("SELECT event_id FROM event WHERE event_name = 'By m1'")['event_id']
        execute("UPDATE user_group SET role = 'member' WHERE userid = %s AND group_id = %s", self.members[1]['userid'], self.pub)
        c.post(f'/events/{mine}/edit/', form(event_name='By m1 edited'))
        self.assertEqual(one('SELECT event_name FROM event WHERE event_id = %s', mine)['event_name'], 'By m1 edited')
        self.bc.post(f'/events/{mine}/edit/', form(event_name='Admin edited'))
        self.assertEqual(one('SELECT event_name FROM event WHERE event_id = %s', mine)['event_name'], 'Admin edited')
        c.post(f'/events/{mine}/delete/')
        self.assertIsNone(one('SELECT 1 AS x FROM event WHERE event_id = %s', mine))

    def test_deleting_removes_the_attendance_too(self):
        self.bc.post(f'/events/{self.e}/delete/')
        self.assertIsNone(one('SELECT 1 AS x FROM event WHERE event_id = %s', self.e))
        self.assertEqual(going(self.e), 0)

    def test_past_events_are_frozen(self):
        old = make_event(self.pub, self.boss, 'Old One', days=-5)
        self.bc.post(f'/events/{old}/edit/', form(event_name='Changed'))
        self.mc.post(f'/events/{old}/join/')
        self.bc.post(f'/events/{old}/leave/')
        self.assertEqual(one('SELECT event_name FROM event WHERE event_id = %s', old)['event_name'], 'Old One')
        self.assertFalse(is_going(self.members[0], old))
        self.assertTrue(is_going(self.boss, old))


class EventListTests(EventTestCase):
    def setUp(self):
        super().setUp()
        self.soon = make_event(self.pub, self.boss, 'Soon', days=1)
        self.later = make_event(self.pub, self.boss, 'Later', days=9, going=[self.members[0]])
        self.old = make_event(self.pub, self.boss, 'Old', days=-4, going=[self.members[0]])
        other = make_group('Other', creator=self.boss)
        self.elsewhere = make_event(other, self.boss, 'Elsewhere', days=2)

    def listed(self, client, query=''):
        out = []
        for i in re.findall(r'href="/events/(\d+)/"', client.get('/events/' + query).content.decode()):
            if int(i) not in out:
                out.append(int(i))
        return out

    def test_upcoming_is_soonest_first_and_hides_past_events(self):
        self.assertEqual(self.listed(self.oc), [self.soon, self.elsewhere, self.later])

    def test_tabs(self):
        self.assertEqual(self.listed(self.mc, '?tab=going'), [self.later])
        self.assertEqual(self.listed(self.mc, '?tab=groups'), [self.soon, self.later])
        self.assertEqual(self.listed(self.mc, '?tab=past'), [self.old])
        self.assertEqual(self.mc.get('/events/?tab=zzz&city=abc&page=x').status_code, 200)

    def test_city_filter(self):
        from tests.base import execute
        execute('UPDATE event SET city_code = %s WHERE event_id = %s', CITY_B, self.later)
        self.assertEqual(self.listed(self.oc, f'?city={CITY_B}'), [self.later])