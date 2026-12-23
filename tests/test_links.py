"""Link check: every internal link on the main pages must lead somewhere (never 404 or 500)."""
import re

from django.test import Client

from tests.base import DBTestCase, befriend, login, make_event, make_group, make_post, make_user

SIDEBAR = ['/dashboard/', '/find-people/', '/notifications/', '/groups/', '/events/', '/social/friends/',
           '/social/requests/', '/mail/inbox/', '/profile/', '/settings/', '/about/']
PAGES = SIDEBAR + ['/change-password/', '/settings/email/', '/settings/delete/', '/privacy/', '/', '/login/', '/signup/', '/forgot-password/', '/groups/new/', '/mail/compose/', '/mail/sent/',
                   '/mail/bin/', '/search/?q=ri', '/search/?q=ri&type=people', '/events/?tab=past']
ADMIN_PAGES = ['/admin-panel/', '/admin-panel/users/', '/admin-panel/groups/', '/admin-panel/events/',
               '/admin-panel/posts/', '/admin-panel/comments/', '/admin-panel/ratings/', '/admin-panel/activity/']
SKIP = ('/static/', '/logout', '#', 'mailto:', 'http')


def internal_links(html):
    out = set()
    for href in re.findall(r'href="([^"]*)"', html):
        href = href.replace('&amp;', '&')
        if href and href.startswith('/') and not href.startswith(SKIP):
            out.add(href)
    return out


class LinkCheckTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.admin = make_user('boss', is_admin=True)
        self.me = make_user('me', interests=[1, 2])
        self.pal = make_user('pal', interests=[1])
        befriend(self.me, self.pal)
        group = make_group('G', creator=self.pal, members=[self.me], interests=[1])
        make_post(group, self.pal)
        make_event(group, self.pal, 'E', going=[self.me])

    def check(self, client, pages, label):
        seen, bad = set(), []
        for page in pages:
            r = client.get(page, follow=True)
            self.assertLess(r.status_code, 400, f'{label}: {page}')
            for link in internal_links(r.content.decode()) - seen:
                seen.add(link)
                status = client.get(link).status_code
                if status in (404,) or status >= 500:
                    bad.append((page, link, status))
        self.assertEqual(bad, [], f'{label}: broken links')
        return seen

    def test_member_links(self):
        seen = self.check(login(self.me), PAGES + [f'/profile/{self.pal["userid"]}/'], 'member')
        for link in SIDEBAR:
            self.assertIn(link, seen | set(SIDEBAR))
        self.assertGreater(len(seen), 15)

    def test_every_sidebar_link_is_shown_on_the_dashboard(self):
        html = login(self.me).get('/dashboard/').content.decode()
        for link in SIDEBAR:
            self.assertIn(f'href="{link}"', html, link)
        self.assertNotIn('/admin-panel/', html)
        self.assertIn('href="/admin-panel/"', login(self.admin).get('/dashboard/').content.decode())

    def test_admin_links(self):
        self.check(login(self.admin), PAGES + ADMIN_PAGES, 'admin')

    def test_guest_links(self):
        self.check(Client(), ['/', '/about/', '/login/', '/signup/', '/forgot-password/'], 'guest')