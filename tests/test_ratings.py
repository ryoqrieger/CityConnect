"""Ratings: who may rate whom, saving, editing, removing and how they show on the profile."""
from unittest import mock
from datetime import timedelta

from django.core.cache import cache
from django.test import Client

from apps.core.utils import local_now
from apps.ratings import repository
from tests.base import DBTestCase, befriend, login, make_event, make_group, make_user, one, q


def stored(rater, ratee):
    return one('SELECT * FROM user_rating WHERE rater_id = %s AND ratee_id = %s', rater['userid'], ratee['userid'])


class RatingTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me, self.pal = make_user('me'), make_user('pal')
        befriend(self.me, self.pal)
        self.client = login(self.me)
        self.url = f'/ratings/{self.pal["userid"]}/'

    def rate(self, value='4', comments='Great', **kw):
        return self.client.post(self.url, {'rating': value, 'comments': comments}, **kw)

    def test_login_needed_and_removal_needs_post(self):
        self.assertEqual(Client().get(self.url).status_code, 302)
        self.assertEqual(Client().post(self.url + 'remove/').status_code, 302)
        self.assertEqual(self.client.get(self.url + 'remove/').status_code, 405)
        self.assertEqual(self.client.get('/ratings/99999999/').status_code, 404)

    def test_a_friend_can_be_rated_then_the_rating_is_edited_not_duplicated(self):
        r = self.rate(follow=True)
        self.assertIn('Rating saved.', r.content.decode())
        self.assertEqual((stored(self.me, self.pal)['rating'], stored(self.me, self.pal)['comments']), (4, 'Great'))
        html = self.client.get(self.url).content.decode()
        self.assertIn('value="4" checked', html.replace('  ', ' ').replace('\n', ' '))
        self.assertIn('Rating updated.', self.rate('2', 'Meh', follow=True).content.decode())
        self.assertEqual(one('SELECT COUNT(*) AS n FROM user_rating')['n'], 1)
        self.assertEqual(stored(self.me, self.pal)['rating'], 2)

    def test_values_and_comment_length_are_checked(self):
        for value in ('0', '6', 'x', ''):
            self.assertEqual(self.rate(value).status_code, 200, value)
        self.assertEqual(self.rate('3', 'c' * 501).status_code, 200)
        self.assertIsNone(stored(self.me, self.pal))
        self.assertEqual(self.rate('3', 'c' * 500).status_code, 302)
        self.assertEqual(self.rate('3', '').status_code, 302)

    def test_strangers_cannot_be_rated(self):
        stranger = make_user('stranger')
        r = self.client.post(f'/ratings/{stranger["userid"]}/', {'rating': '5'}, follow=True)
        self.assertIn('You can rate friends and people you have attended an event with.', r.content.decode())
        self.assertIsNone(stored(self.me, stranger))

    def test_people_met_at_a_past_event_can_be_rated_but_not_a_future_one(self):
        other = make_user('other')
        group = make_group('G', creator=self.pal, members=[self.me, other])
        make_event(group, other, 'Future', days=2, going=[self.me])
        now = local_now()
        self.assertEqual(repository.rating_blocker(self.me['userid'], other['userid'], now), 'not_eligible')
        make_event(group, other, 'Past', days=-2, going=[self.me])
        self.assertIsNone(repository.rating_blocker(self.me['userid'], other['userid'], now))
        self.assertEqual(self.client.post(f'/ratings/{other["userid"]}/', {'rating': '5'}).status_code, 302)
        self.assertEqual(stored(self.me, other)['rating'], 5)

    def test_nobody_rates_themselves_or_a_restricted_account(self):
        r = self.client.post(f'/ratings/{self.me["userid"]}/', {'rating': '5'}, follow=True)
        self.assertIn('You cannot rate yourself.', r.content.decode())
        bad = make_user('bad', is_restricted=True)
        befriend(self.me, bad)
        r = self.client.post(f'/ratings/{bad["userid"]}/', {'rating': '5'}, follow=True)
        self.assertIn('You cannot rate that account.', r.content.decode())
        self.assertEqual(one('SELECT COUNT(*) AS n FROM user_rating')['n'], 0)

    def test_removing(self):
        self.rate()
        self.assertIn('Your rating was removed.', self.client.post(self.url + 'remove/', follow=True).content.decode())
        self.assertIsNone(stored(self.me, self.pal))
        self.assertIn('You had not rated that person.', self.client.post(self.url + 'remove/', follow=True).content.decode())

    def test_removal_only_touches_my_own_rating(self):
        third = make_user('third')
        befriend(third, self.pal)
        login(third).post(self.url, {'rating': '5'})
        self.client.post(self.url + 'remove/')
        self.assertIsNotNone(stored(third, self.pal))

    def test_the_profile_shows_the_average_and_the_reviews(self):
        third = make_user('third')
        befriend(third, self.pal)
        self.rate('5', 'Wonderful pal')
        login(third).post(self.url, {'rating': '3', 'comments': 'Fine'})
        html = self.client.get(f'/profile/{self.pal["userid"]}/').content.decode()
        self.assertIn('Wonderful pal', html)
        self.assertIn('★★★★★', html)
        self.assertIn('4.0', html)

    def test_comments_are_escaped(self):
        self.rate('5', '<script>alert(1)</script>')
        html = self.client.get(f'/profile/{self.pal["userid"]}/').content.decode()
        self.assertNotIn('<script>alert(1)', html)
        self.assertIn('&lt;script&gt;', html)

    @mock.patch('apps.ratings.views.RATING_RATE_WINDOW', 10 ** 7)  # a window that cannot roll over mid-test, even on a slow computer
    def test_rating_is_limited_to_twenty_an_hour(self):
        cache.clear()
        codes = [self.rate(str(1 + i % 5)).status_code for i in range(21)]
        self.assertEqual(codes[:20], [302] * 20)
        self.assertEqual(codes[20], 200)

    def test_csrf_is_enforced(self):
        c = Client(enforce_csrf_checks=True)
        c.cookies.update(self.client.cookies)
        self.assertEqual(c.post(self.url, {'rating': '5'}).status_code, 403)