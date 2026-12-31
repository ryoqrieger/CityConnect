"""Who may open what: every page that has no id in its address is checked against every kind of visitor."""
from django.test import Client
from django.urls import get_resolver

from tests.base import DBTestCase, login, make_user

PUBLIC = {'', 'about/', 'login/', 'signup/', 'signup/verify/', 'forgot-password/', 'health/', 'neighborhoods/',
          'manifest.webmanifest', 'sw.js', 'offline/'}


def fixed_routes():
    """Every route that needs no id in its address, as '/path/' strings."""
    def walk(patterns, prefix=''):
        for p in patterns:
            if hasattr(p, 'url_patterns'):
                yield from walk(p.url_patterns, prefix + str(p.pattern))
            else:
                yield prefix + str(p.pattern)
    return sorted(r for r in walk(get_resolver().url_patterns) if '<' not in r)


class RoutePermissionTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.routes = fixed_routes()
        self.member = login(make_user('nila'))
        self.admin = login(make_user('ria', is_admin=True))

    def test_route_list_is_not_empty(self):
        self.assertGreater(len(self.routes), 30)

    def test_guests_are_sent_to_login_on_every_private_page(self):
        guest = Client()
        for route in self.routes:
            if route in PUBLIC or route in ('logout/', 'signup/resend/'):
                continue
            r = guest.get('/' + route)
            if route == 'badges/':      # the polling script's address answers guests with 401 JSON, not a redirect
                self.assertEqual(r.status_code, 401, route)
                continue
            self.assertIn(r.status_code, (302, 405), route)
            if r.status_code == 302:
                self.assertTrue(r['Location'].startswith('/login/'), route)

    def test_public_pages_open_for_guests(self):
        for route in PUBLIC - {'neighborhoods/', 'signup/verify/', 'health/'}:
            self.assertEqual(Client().get('/' + route).status_code, 200, route)

    def test_no_page_ever_crashes_for_a_member_or_an_admin(self):
        for client in (self.member, self.admin):
            for route in self.routes:
                if route in ('logout/',):
                    continue
                self.assertLess(client.get('/' + route).status_code, 500, route)

    def test_admin_panel_is_closed_to_members_and_open_to_admins(self):
        admin_routes = [r for r in self.routes if r.startswith('admin-panel/')]
        self.assertGreaterEqual(len(admin_routes), 8)
        for route in admin_routes:
            self.assertEqual(self.member.get('/' + route).status_code, 403, route)
            self.assertEqual(self.admin.get('/' + route).status_code, 200, route)

    def test_members_get_no_admin_link_in_the_sidebar(self):
        self.assertNotIn('/admin-panel/', self.member.get('/dashboard/').content.decode())
        self.assertIn('/admin-panel/', self.admin.get('/dashboard/').content.decode())


class RestrictedUserTests(DBTestCase):
    def test_restricted_users_cannot_sign_in(self):
        bad = make_user('shanto', is_restricted=True)
        r = Client().post('/login/', {'username': 'shanto', 'password': bad['password']})
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'restricted', r.content)

    def test_restricted_users_are_hidden_from_search_and_find_people(self):
        me = make_user('me', interests=(1,))
        bad = make_user('shanto', interests=(1,), is_restricted=True)
        c = login(me)
        link = f'/profile/{bad["userid"]}/'
        self.assertNotIn(link, c.get('/find-people/').content.decode())
        self.assertNotIn(link, c.get('/search/?q=shanto&type=people').content.decode())

    def test_restricted_users_cannot_be_befriended(self):
        me = make_user('me')
        bad = make_user('shanto', is_restricted=True)
        login(me).post(f'/social/request/send/{bad["userid"]}/')
        from tests.base import one
        self.assertEqual(one('SELECT COUNT(*) AS n FROM friendrequest')['n'], 0)


class AdminOnlyActionsTests(DBTestCase):
    def test_members_cannot_use_admin_actions_even_with_a_direct_request(self):
        member = make_user('nila')
        victim = make_user('victim')
        c = login(member)
        for url in (f'/admin-panel/users/{victim["userid"]}/restrict/', '/admin-panel/posts/1/delete/'):
            self.assertEqual(c.post(url).status_code, 403, url)
        from tests.base import one
        self.assertFalse(one('SELECT is_restricted FROM users WHERE userid = %s', victim['userid'])['is_restricted'])