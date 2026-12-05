"""Search: people and groups, safe matching, limits and what stays hidden."""
import re

from unittest import mock
from django.core.cache import cache
from django.test import Client

from tests.base import CITY_B, DBTestCase, NB_B, login, make_group, make_user


def ids(html, kind):
    out = []
    for i in re.findall(rf'href="/{kind}/(\d+)/"', html):
        if int(i) not in out:
            out.append(int(i))
    return out


class SearchTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me = make_user('me')
        self.client = login(self.me)
        self.ria = make_user('ria')
        self.riana = make_user('riana')
        self.maria = make_user('maria')
        self.far = make_user('zed', city=CITY_B, neighborhood=NB_B)
        self.gone = make_user('riagone', is_restricted=True)

    def get(self, q, **extra):
        return self.client.get('/search/', {'q': q, **extra}).content.decode()

    def test_login_needed_and_only_get_allowed(self):
        self.assertEqual(Client().get('/search/?q=ria').status_code, 302)
        self.assertEqual(self.client.post('/search/', {'q': 'ria'}).status_code, 405)

    def test_empty_and_short_queries(self):
        self.assertEqual(self.client.get('/search/').status_code, 200)
        self.assertEqual(ids(self.get('r'), 'profile'), [])
        self.assertIn('at least', self.get('r'))

    def test_people_exact_then_prefix_then_contains(self):
        self.assertEqual(ids(self.get('ria', type='people'), 'profile'),
                         [self.ria['userid'], self.riana['userid'], self.maria['userid']])

    def test_restricted_and_self_are_hidden(self):
        found = ids(self.get('ria', type='people'), 'profile')
        self.assertNotIn(self.gone['userid'], found)
        self.assertEqual(ids(self.get('me', type='people'), 'profile').count(self.me['userid']), 0)

    def test_people_are_found_by_neighborhood_and_city(self):
        self.assertEqual(ids(self.get('Pahartali', type='people'), 'profile'), [self.far['userid']])
        self.assertEqual(ids(self.get('Chattogram', type='people'), 'profile'), [self.far['userid']])

    def test_groups_by_name_and_description_and_private_groups_hidden(self):
        pub = make_group('Cricket Club', creator=self.ria, description='weekend games')
        priv = make_group('Cricket Secret', private=True, creator=self.ria)
        self.assertEqual(ids(self.get('cricket', type='groups'), 'groups'), [pub])
        self.assertEqual(ids(self.get('weekend', type='groups'), 'groups'), [pub])
        mine = make_group('Cricket Inner', private=True, creator=self.me)
        self.assertEqual(sorted(ids(self.get('cricket', type='groups'), 'groups')), sorted([pub, mine]))
        self.assertNotIn(priv, ids(self.get('cricket'), 'groups'))

    def test_percent_and_underscore_are_plain_characters(self):
        make_user('a_b_user')
        make_user('axbxuser')
        self.assertEqual(len(ids(self.get('a_b', type='people'), 'profile')), 1)
        self.assertEqual(ids(self.get('%%', type='people'), 'profile'), [])
        self.assertEqual(self.client.get('/search/', {'q': "'; DROP TABLE users; --"}).status_code, 200)

    def test_output_is_escaped_and_long_text_is_cut(self):
        html = self.get('<script>alert(1)</script>')
        self.assertNotIn('<script>alert(1)', html)
        self.assertEqual(self.client.get('/search/', {'q': 'x' * 500}).status_code, 200)

    def test_all_shows_a_preview_and_the_tabs_show_everyone_paged(self):
        for i in range(14):
            make_user(f'pager{i:02d}')
        self.assertEqual(len(ids(self.get('pager', type='people'), 'profile')), 12)
        self.assertEqual(len(ids(self.get('pager', type='people', page=2), 'profile')), 2)
        self.assertLessEqual(len(ids(self.get('pager'), 'profile')), 12)
        self.assertEqual(self.client.get('/search/', {'q': 'pager', 'type': 'bogus', 'page': 'x'}).status_code, 200)

    @mock.patch('apps.core.views.SEARCH_RATE_WINDOW', 10 ** 7)  # a window that cannot roll over mid-test, even on a slow computer
    def test_rate_limit(self):
        cache.clear()
        for _ in range(30):
            self.get('ria')
        self.assertIn('searching too fast', self.get('ria'))