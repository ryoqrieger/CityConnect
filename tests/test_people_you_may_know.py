"""Sprint 10: mutual friends and "People you may know"."""
from django.test import Client

from apps.accounts import matching, repository
from apps.core.components import MUTUAL_NAMES_SHOWN, PEOPLE_SUGGESTIONS_SHOWN
from tests.base import DBTestCase, befriend, execute, login, make_user, one
from tests.test_request_connection import CountConnections


def block(a, b):
    execute('INSERT INTO user_block (blocker_id, blocked_id) VALUES (%s, %s)', a['userid'], b['userid'])


class Base(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me = make_user('me', interests=(1, 2))
        self.f1, self.f2 = make_user('friendone'), make_user('friendtwo')
        self.zoe = make_user('zoe', interests=(1,))     # two mutual friends
        self.amy = make_user('amy')                     # one mutual friend
        self.stranger = make_user('stranger', interests=(1, 2))
        befriend(self.me, self.f1)
        befriend(self.me, self.f2)
        befriend(self.f1, self.zoe)
        befriend(self.zoe, self.f2)
        befriend(self.amy, self.f1)
        self.c = login(self.me)

    def names(self):
        return [r['username'] for r in matching.people_you_may_know(self.me['userid'], 20)]

    def page(self, query='?scope=mutual'):
        return self.c.get('/find-people/' + query)


class SuggestionRuleTests(Base):
    def test_ranked_by_mutual_friends(self):
        rows = matching.people_you_may_know(self.me['userid'], 20)
        self.assertEqual([(r['username'], r['mutual']) for r in rows], [('zoe', 2), ('amy', 1)])
        self.assertEqual(rows[0]['mutual_names'], ['friendone', 'friendtwo'])
        self.assertEqual(rows[0]['shared_names'], [one('SELECT interest_name FROM interest WHERE interest_id = 1')
                                                   ['interest_name']])

    def test_the_best_match_comes_first_even_when_only_one_is_asked_for(self):
        self.assertEqual([r['username'] for r in matching.people_you_may_know(self.me['userid'], 1)], ['zoe'])

    def test_count_matches_rows(self):
        self.assertEqual(repository.count_suggestions(self.me['userid']), 2)

    def test_ties_are_by_name(self):
        bea = make_user('Bea')
        befriend(self.f2, bea)
        self.assertEqual(self.names(), ['zoe', 'amy', 'Bea'])

    def test_never_myself_my_friends_or_people_with_no_link(self):
        befriend(self.f1, self.f2)
        self.assertEqual(self.names(), ['zoe', 'amy'])

    def test_blocks_hide_in_both_directions(self):
        block(self.me, self.zoe)
        block(self.amy, self.me)
        self.assertEqual(self.names(), [])
        self.assertEqual(repository.count_suggestions(self.me['userid']), 0)

    def test_restricted_and_unsearchable_people_are_hidden(self):
        execute('UPDATE users SET is_restricted = TRUE WHERE userid = %s', self.zoe['userid'])
        execute('UPDATE users SET searchable = FALSE WHERE userid = %s', self.amy['userid'])
        self.assertEqual(self.names(), [])

    def test_a_restricted_friend_is_not_a_connection(self):
        execute('UPDATE users SET is_restricted = TRUE WHERE userid = %s', self.f1['userid'])
        rows = matching.people_you_may_know(self.me['userid'], 20)
        self.assertEqual([(r['username'], r['mutual'], r['mutual_names']) for r in rows], [('zoe', 1, ['friendtwo'])])

    def test_friends_only_profiles_reveal_nothing_but_the_name(self):
        execute("UPDATE users SET profile_visibility = 'friends' WHERE userid = %s", self.zoe['userid'])
        row = matching.people_you_may_know(self.me['userid'], 20)[0]
        self.assertTrue(row['hidden'])
        for key in ('mutual', 'mutual_names', 'shared_names', 'city_name', 'area_name'):
            self.assertIsNone(row[key], key)
        dash = self.c.get('/dashboard/').content.decode()
        self.assertIn('Friend of a friend', dash)
        self.assertNotIn('2 mutual friends', dash)
        self.assertIn('Private profile', self.page().content.decode())

    def test_only_a_few_names_are_listed(self):
        for i in range(MUTUAL_NAMES_SHOWN + 2):
            friend = make_user(f'extra{i}')
            befriend(self.me, friend)
            befriend(friend, self.zoe)
        row = matching.people_you_may_know(self.me['userid'], 20)[0]
        self.assertEqual(row['mutual'], 2 + MUTUAL_NAMES_SHOWN + 2)
        self.assertEqual(len(row['mutual_names']), MUTUAL_NAMES_SHOWN)

    def test_pending_requests_are_shown_as_such(self):
        execute('INSERT INTO friendrequest (sender_id, receiver_id) VALUES (%s, %s)', self.me['userid'],
                self.zoe['userid'])
        execute('INSERT INTO friendrequest (sender_id, receiver_id) VALUES (%s, %s)', self.amy['userid'],
                self.me['userid'])
        states = {r['username']: r['request_state'] for r in matching.people_you_may_know(self.me['userid'], 20)}
        self.assertEqual(states, {'zoe': 'sent', 'amy': 'received'})


class DashboardTests(Base):
    def test_card_lists_suggestions_with_add_buttons(self):
        html = self.c.get('/dashboard/').content.decode()
        self.assertIn('People you may know', html)
        self.assertIn('2 mutual friends', html)
        self.assertIn('1 mutual friend<', html)
        self.assertIn(f"/social/request/send/{self.zoe['userid']}/", html)
        self.assertIn('scope=mutual', html)
        self.assertNotIn(f"/profile/{self.stranger['userid']}/", html)

    def test_no_card_without_suggestions(self):
        html = login(self.stranger).get('/dashboard/').content.decode()
        self.assertNotIn('People you may know', html)

    def test_the_card_is_short(self):
        for i in range(PEOPLE_SUGGESTIONS_SHOWN + 3):
            befriend(self.f1, make_user(f'fof{i}'))
        html = self.c.get('/dashboard/').content.decode()
        self.assertEqual(html.count('/social/request/send/'), PEOPLE_SUGGESTIONS_SHOWN)

    def test_adding_from_the_card_comes_back_to_the_dashboard(self):
        r = self.c.post(f"/social/request/send/{self.zoe['userid']}/", {'next': '/dashboard/'})
        self.assertEqual(r['Location'], '/dashboard/')
        self.assertIn('Request sent', self.c.get('/dashboard/').content.decode())

    def test_one_connection_and_nothing_written(self):
        with CountConnections() as counter:
            self.c.get('/dashboard/')
        self.assertEqual(len(counter.opened), 1)
        self.assertEqual(one('SELECT COUNT(*) AS n FROM friendrequest')['n'], 0)


class FindPeopleTabTests(Base):
    def test_tab_is_offered(self):
        self.assertIn('?scope=mutual', self.c.get('/find-people/').content.decode())

    def test_mutual_tab_lists_friends_of_friends(self):
        html = self.page().content.decode()
        self.assertIn('Friends of your friends', html)
        self.assertLess(html.index('<strong>zoe</strong>'), html.index('<strong>amy</strong>'))
        self.assertNotIn('<strong>stranger</strong>', html)
        self.assertIn('2 matches', html)

    def test_other_tabs_still_work(self):
        for scope in ('city', 'neighborhood'):
            html = self.c.get(f'/find-people/?scope={scope}').content.decode()
            self.assertIn('<strong>stranger</strong>', html)

    def test_empty_state(self):
        html = login(self.stranger).get('/find-people/?scope=mutual').content.decode()
        self.assertIn('No suggestions yet', html)

    def test_pages_follow_each_other(self):
        for i in range(25):
            befriend(self.f1, make_user(f'fof{i:02d}'))
        first = matching.find_people(self.me['userid'], 'mutual', 1)
        second = matching.find_people(self.me['userid'], 'mutual', 2)
        ids = [r['userid'] for r in first[3]] + [r['userid'] for r in second[3]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(first[2].total, 27)


class ProfileMutualTests(Base):
    def profile(self, user, client=None):
        return (client or self.c).get(f"/profile/{user['userid']}/").content.decode()

    def test_count_and_names_on_a_profile(self):
        self.assertIn('2 mutual friends: friendone, friendtwo', self.profile(self.zoe))
        self.assertIn('1 mutual friend: friendone', self.profile(self.amy))

    def test_a_restricted_friend_is_not_listed_as_mutual(self):
        execute('UPDATE users SET is_restricted = TRUE WHERE userid = %s', self.f1['userid'])
        self.assertIn('1 mutual friend: friendtwo', self.profile(self.zoe))

    def test_nothing_when_there_are_none_or_on_my_own_page(self):
        self.assertNotIn('mutual friend', self.profile(self.stranger))
        self.assertNotIn('mutual friend', self.profile(self.me))

    def test_a_friends_only_profile_shows_no_mutual_friends(self):
        execute("UPDATE users SET profile_visibility = 'friends' WHERE userid = %s", self.zoe['userid'])
        self.assertNotIn('mutual friend', self.profile(self.zoe))

    def test_more_than_the_named_ones(self):
        for i in range(MUTUAL_NAMES_SHOWN):
            friend = make_user(f'extra{i}')
            befriend(self.me, friend)
            befriend(friend, self.zoe)
        self.assertIn('and others', self.profile(self.zoe))

    def test_blocked_profiles_stay_missing(self):
        block(self.zoe, self.me)
        self.assertEqual(self.c.get(f"/profile/{self.zoe['userid']}/").status_code, 404)

    def test_guests_see_nothing(self):
        self.assertEqual(Client().get('/find-people/?scope=mutual').status_code, 302)