"""Find People (Strategy pattern), sending / answering friend requests, friend lists."""
import re
import threading
from unittest import mock

from django.test import Client

from apps.accounts import matching
from apps.social import repository as social
from tests.base import (CITY_A, CITY_B, INTERESTS, NB_A, NB_A2, NB_B, DBTestCase, are_friends, befriend, execute,
                        login, make_user, one, q)

PROFILE_LINK = re.compile(r'class="table-user" href="/profile/(\d+)/"')


def pending(a, b):
    return q("""SELECT 1 FROM friendrequest WHERE status = 'pending' AND
                ((sender_id = %s AND receiver_id = %s) OR (sender_id = %s AND receiver_id = %s))""",
             a['userid'], b['userid'], b['userid'], a['userid'])


def status_of(request_id):
    return one('SELECT status FROM friendrequest WHERE request_id = %s', request_id)['status']


class MatchingStrategyTests(DBTestCase):
    def test_two_strategies_and_a_safe_fallback(self):
        self.assertEqual(list(matching.STRATEGIES), ['city', 'neighborhood', 'mutual'])
        self.assertEqual(matching.get_strategy('zzz').scope, 'city')
        self.assertEqual(matching.get_strategy(None).scope, 'city')
        self.assertTrue(all(hasattr(s, 'count') and hasattr(s, 'rows') for s in matching.STRATEGIES.values()))


class FindPeopleTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me = make_user('me', interests=(1, 2, 3))
        self.best = make_user('best', interests=(1, 2, 3))                       # same neighborhood, shares 3
        self.good = make_user('good', neighborhood=NB_A2, interests=(1, 2))      # same city, shares 2
        self.far = make_user('far', city=CITY_B, neighborhood=NB_B, interests=(1, 2, 3))   # other city
        self.nothing = make_user('nothing', interests=(4, 5))                    # shares nothing
        self.restricted = make_user('shanto', interests=(1, 2, 3), is_restricted=True)
        self.friend = make_user('friend', interests=(1, 2, 3))
        befriend(self.me, self.friend)
        self.client = login(self.me)

    def found(self, scope='city'):
        return [int(i) for i in re.findall(r'href="/profile/(\d+)/"', self.client.get(f'/find-people/?scope={scope}').content.decode())]

    def test_login_needed(self):
        self.assertEqual(Client().get('/find-people/').status_code, 302)

    def test_same_city_ranked_by_shared_interests(self):
        self.assertEqual(self.found('city'), [self.best['userid'], self.good['userid']])

    def test_same_neighborhood_is_a_subset(self):
        self.assertEqual(self.found('neighborhood'), [self.best['userid']])

    def test_never_lists_self_friends_restricted_or_strangers_without_shared_interests(self):
        ids = self.found('city')
        for person in (self.me, self.friend, self.restricted, self.nothing, self.far):
            self.assertNotIn(person['userid'], ids)

    def test_junk_parameters_are_safe(self):
        self.assertEqual(self.client.get('/find-people/?page=9999').status_code, 200)
        r = self.client.get('/find-people/?page=abc&scope=<script>')
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(b'<script>', r.content)

    def test_both_strategies_are_offered(self):
        html = self.client.get('/find-people/').content.decode()
        self.assertIn('Same city', html)
        self.assertIn('Same neighborhood', html)

    def test_paging_at_ten_rows(self):
        for i in range(14):
            make_user(f'extra{i:02d}', interests=(1,))
        first = self.found('city')
        self.assertEqual(len(first), 10)
        second = [int(i) for i in re.findall(r'href="/profile/(\d+)/"', self.client.get('/find-people/?page=2').content.decode())]
        self.assertEqual(len(second), 6)
        self.assertFalse(set(first) & set(second))

    def test_someone_with_no_interests_sees_a_friendly_empty_state(self):
        loner = make_user('loner')
        self.assertIn('No new people found', login(loner).get('/find-people/').content.decode())


class SendRequestTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me = make_user('me', interests=(1,))
        self.you = make_user('you', interests=(1,))
        self.client = login(self.me)
        self.url = f'/social/request/send/{self.you["userid"]}/'

    def test_send_creates_one_pending_request_and_redirects_back(self):
        r = self.client.post(self.url, {'next': '/find-people/?scope=city&page=1'})
        self.assertEqual((r.status_code, r['Location']), (302, '/find-people/?scope=city&page=1'))
        self.assertEqual(len(pending(self.me, self.you)), 1)
        html = self.client.get('/find-people/').content.decode()
        self.assertIn('Request sent', html)

    def test_duplicates_are_refused(self):
        self.client.post(self.url)
        self.client.post(self.url)
        self.assertEqual(len(pending(self.me, self.you)), 1)
        self.assertIn(b'already waiting', self.client.get('/find-people/').content)

    def test_cannot_send_when_they_already_asked_me(self):
        execute('INSERT INTO friendrequest (sender_id, receiver_id) VALUES (%s, %s)', self.you['userid'], self.me['userid'])
        self.assertIn('Respond', self.client.get('/find-people/').content.decode())
        self.client.post(self.url)
        self.assertEqual(len(pending(self.me, self.you)), 1)

    def test_blocked_targets(self):
        bad = make_user('shanto', is_restricted=True)
        friend = make_user('pal')
        befriend(self.me, friend)
        for target in (self.me['userid'], bad['userid'], friend['userid'], 999999):
            before = one('SELECT COUNT(*) AS n FROM friendrequest')['n']
            r = self.client.post(f'/social/request/send/{target}/')
            self.assertEqual(r.status_code, 302)
            self.assertEqual(one('SELECT COUNT(*) AS n FROM friendrequest')['n'], before, target)

    def test_method_login_csrf_and_next_rules(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.assertEqual(Client().post(self.url).status_code, 302)
        self.assertEqual(len(pending(self.me, self.you)), 0)
        c = Client(enforce_csrf_checks=True)
        c.cookies.update(self.client.cookies)
        self.assertEqual(c.post(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, {'next': 'https://evil.example/'})['Location'], '/find-people/')

    def test_a_race_is_stopped_by_the_database(self):
        self.client.post(self.url)
        with mock.patch.object(social, '_find_blocker', return_value=(None, {'username': 'x'})):
            outcome = social.send_request(self.me['userid'], self.you['userid'])
        self.assertEqual(outcome[0], 'pending')
        self.assertEqual(len(pending(self.me, self.you)), 1)

    def test_after_a_decline_a_new_request_is_allowed(self):
        self.client.post(self.url)
        execute("UPDATE friendrequest SET status = 'declined'")
        self.assertEqual(social.send_request(self.me['userid'], self.you['userid'])[0], 'sent')


class AnswerRequestTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me = make_user('me')
        self.tahm = make_user('tahm')
        self.third = make_user('third')
        self.me_c, self.tahm_c, self.third_c = login(self.me), login(self.tahm), login(self.third)
        self.tahm_c.post(f'/social/request/send/{self.me["userid"]}/')
        self.rid = one("SELECT request_id FROM friendrequest WHERE status = 'pending'")['request_id']

    def test_each_side_sees_the_right_buttons(self):
        html = self.me_c.get('/social/requests/').content.decode()
        self.assertIn(f'/social/request/{self.rid}/accept/', html)
        self.assertIn(f'/social/request/{self.rid}/decline/', html)
        self.assertIn(f'/social/request/{self.rid}/cancel/', self.tahm_c.get('/social/requests/sent/').content.decode())
        self.assertIn('Wants to be your friend', self.me_c.get(f'/profile/{self.tahm["userid"]}/').content.decode())
        self.assertIn('Cancel request', self.tahm_c.get(f'/profile/{self.me["userid"]}/').content.decode())

    def test_only_the_right_person_can_act(self):
        for action in ('accept', 'decline', 'cancel'):
            self.third_c.post(f'/social/request/{self.rid}/{action}/')
        self.tahm_c.post(f'/social/request/{self.rid}/accept/')   # sender cannot accept own request
        self.me_c.post(f'/social/request/{self.rid}/cancel/')     # receiver cannot cancel
        self.assertEqual(status_of(self.rid), 'pending')

    def test_actions_are_post_login_and_csrf_protected(self):
        for action in ('accept', 'decline', 'cancel'):
            self.assertEqual(self.me_c.get(f'/social/request/{self.rid}/{action}/').status_code, 405)
        self.assertEqual(self.me_c.get(f'/social/friends/{self.tahm["userid"]}/remove/').status_code, 405)
        self.assertEqual(Client().post(f'/social/request/{self.rid}/accept/').status_code, 302)
        c = Client(enforce_csrf_checks=True)
        c.cookies.update(self.me_c.cookies)
        self.assertEqual(c.post(f'/social/request/{self.rid}/accept/').status_code, 403)
        self.assertEqual(status_of(self.rid), 'pending')

    def test_accept_makes_one_friendship_with_the_smaller_id_first(self):
        r = self.me_c.post(f'/social/request/{self.rid}/accept/', {'next': f'/profile/{self.tahm["userid"]}/'})
        self.assertEqual(r['Location'], f'/profile/{self.tahm["userid"]}/')
        row = one('SELECT user1_id, user2_id FROM friendship')
        self.assertLess(row['user1_id'], row['user2_id'])
        self.assertEqual(status_of(self.rid), 'accepted')
        self.assertIn(b'now friends', self.me_c.get('/social/friends/').content)
        self.me_c.post(f'/social/request/{self.rid}/accept/')
        self.assertEqual(one('SELECT COUNT(*) AS n FROM friendship')['n'], 1)
        self.assertNotIn(f'/profile/{self.tahm["userid"]}/', self.me_c.get('/find-people/').content.decode())

    def test_unfriend(self):
        self.me_c.post(f'/social/request/{self.rid}/accept/')
        self.me_c.post(f'/social/friends/{self.tahm["userid"]}/remove/')
        self.assertFalse(are_friends(self.me, self.tahm))
        self.me_c.post(f'/social/friends/{self.tahm["userid"]}/remove/')
        self.assertIn(b'not friends', self.me_c.get('/social/friends/').content)
        self.assertEqual(social.send_request(self.me['userid'], self.tahm['userid'])[0], 'sent')

    def test_decline(self):
        self.me_c.post(f'/social/request/{self.rid}/decline/')
        self.assertEqual(status_of(self.rid), 'declined')
        self.assertFalse(are_friends(self.me, self.tahm))
        self.assertNotIn(f'/social/request/{self.rid}/', self.me_c.get('/social/requests/').content.decode())

    def test_cancel_deletes_the_request(self):
        self.tahm_c.post(f'/social/request/{self.rid}/cancel/')
        self.assertIsNone(one('SELECT 1 AS x FROM friendrequest WHERE request_id = %s', self.rid))

    def test_eight_simultaneous_accepts_make_exactly_one_friendship(self):
        results = []
        threads = [threading.Thread(target=lambda: results.append(social.accept_request(self.me['userid'], self.rid)))
                   for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(1 for r in results if r), 1)
        self.assertEqual(one('SELECT COUNT(*) AS n FROM friendship')['n'], 1)


class ListsTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me = make_user('me')
        self.client = login(self.me)

    def test_friends_list_is_alphabetical_and_paged(self):
        people = [make_user(name) for name in ('delta', 'Alpha', 'charlie', 'bravo')]
        for p in people:
            befriend(self.me, p)
        names = [one('SELECT username FROM users WHERE userid = %s', int(i))['username']
                 for i in PROFILE_LINK.findall(self.client.get('/social/friends/').content.decode())]
        self.assertEqual(names, ['Alpha', 'bravo', 'charlie', 'delta'])
        self.assertEqual(Client().get('/social/friends/').status_code, 302)

    def test_requests_page_pages_at_ten_and_clamps(self):
        for i in range(23):
            sender = make_user(f'sender{i:02d}')
            execute('INSERT INTO friendrequest (sender_id, receiver_id) VALUES (%s, %s)', sender['userid'], self.me['userid'])
        page1 = self.client.get('/social/requests/').content.decode()
        self.assertEqual(len(re.findall(r'/accept/', page1)), 10)
        self.assertIn('Received (23)', page1)
        self.assertEqual(len(re.findall(r'/accept/', self.client.get('/social/requests/?page=3').content.decode())), 3)
        self.assertEqual(self.client.get('/social/requests/?page=999').status_code, 200)

    def test_empty_states_render(self):
        self.assertEqual(self.client.get('/social/requests/').status_code, 200)
        self.assertEqual(self.client.get('/social/requests/sent/').status_code, 200)
        self.assertEqual(self.client.get('/social/friends/').status_code, 200)