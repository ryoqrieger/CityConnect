"""Groups: discovering, joining, private groups, posts, comments and the group-admin tools."""
import re
import threading

from unittest import mock
from django.core.cache import cache
from django.test import Client

from apps.groups import repository as groups
from tests.base import (INTERESTS, DBTestCase, befriend, execute, login, make_comment, make_group, make_post,
                        make_user, one, q, role_in)

VIEW_LINK = re.compile(r'href="/groups/(\d+)/">View')


def count(sql, *params):
    return one(sql, *params)['n']


class DiscoverTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me = make_user('me')
        self.owner = make_user('owner')
        self.big = make_group('Big Club', creator=self.owner, members=[make_user(f'm{i}') for i in range(3)], interests=[1])
        self.small = make_group('Alpha Club', creator=self.owner, interests=[2])
        self.private = make_group('Secret Club', private=True, creator=self.owner)
        self.client = login(self.me)

    def listed(self, query=''):
        return [int(i) for i in VIEW_LINK.findall(self.client.get('/groups/' + query).content.decode())]

    def test_login_needed(self):
        for url in ('/groups/', '/groups/new/', f'/groups/{self.big}/'):
            self.assertEqual(Client().get(url).status_code, 302, url)

    def test_discover_shows_public_groups_biggest_first_and_hides_private_ones(self):
        self.assertEqual(self.listed(), [self.big, self.small])
        self.assertNotIn('Secret Club', self.client.get('/groups/').content.decode())

    def test_member_counts_are_shown(self):
        html = self.client.get('/groups/').content.decode()
        self.assertIn('4 members', html)
        self.assertIn('1 member', html)

    def test_interest_filter(self):
        self.assertEqual(self.listed('?interest=2'), [self.small])

    def test_junk_parameters_are_safe(self):
        self.assertEqual(self.client.get('/groups/?tab=zzz&interest=abc&page=x').status_code, 200)

    def test_my_groups_tab_shows_private_groups_to_members_only(self):
        owner = login(self.owner)
        html = owner.get('/groups/?tab=mine').content.decode()
        self.assertIn('Secret Club', html)
        self.assertIn('Private', html)
        self.assertNotIn('Secret Club', owner.get('/groups/').content.decode())
        self.assertNotIn('Secret Club', self.client.get('/groups/?tab=mine').content.decode())

    def test_unknown_group_is_404(self):
        self.assertEqual(self.client.get('/groups/99999/').status_code, 404)


class PrivateGroupTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.outsider = make_user('outsider')
        self.member = make_user('member')
        self.group = make_group('Secret Club', private=True, creator=self.member)
        self.post = make_post(self.group, self.member, 'secret post')
        self.client = login(self.outsider)

    def test_outsiders_get_404_for_everything(self):
        g = self.group
        self.assertEqual(self.client.get(f'/groups/{g}/').status_code, 404)
        self.assertEqual(self.client.post(f'/groups/{g}/join/').status_code, 404)
        self.assertEqual(self.client.get(f'/groups/{g}/members/').status_code, 404)
        self.assertEqual(self.client.get(f'/groups/{g}/edit/').status_code, 404)
        self.assertIsNone(role_in(self.outsider, g))

    def test_outsiders_cannot_post_or_comment(self):
        self.client.post(f'/groups/{self.group}/post/', {'content': 'hi'})
        self.client.post(f'/groups/post/{self.post}/comment/', {'content': 'sneaky'})
        self.assertEqual(count('SELECT COUNT(*) AS n FROM grouppost'), 1)
        self.assertEqual(count('SELECT COUNT(*) AS n FROM groupcomment'), 0)

    def test_members_can_open_it(self):
        self.assertEqual(login(self.member).get(f'/groups/{self.group}/').status_code, 200)


class JoinLeaveTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me = make_user('me')
        self.admin = make_user('boss')
        self.group = make_group('Open Club', creator=self.admin)
        self.client = login(self.me)

    def test_non_members_see_info_and_a_join_button_but_no_conversation(self):
        make_post(self.group, self.admin, 'hello')
        html = self.client.get(f'/groups/{self.group}/').content.decode()
        self.assertIn('Join to see the conversation', html)
        self.assertNotIn('Write a post', html)
        self.assertNotIn('class="card card-white post"', html)

    def test_join_then_leave(self):
        r = self.client.post(f'/groups/{self.group}/join/')
        self.assertEqual((r.status_code, r['Location']), (302, f'/groups/{self.group}/'))
        self.assertEqual(role_in(self.me, self.group), 'member')
        self.client.post(f'/groups/{self.group}/join/')
        self.assertEqual(count('SELECT COUNT(*) AS n FROM user_group WHERE userid = %s', self.me['userid']), 1)
        self.client.post(f'/groups/{self.group}/leave/')
        self.assertIsNone(role_in(self.me, self.group))

    def test_join_rules(self):
        self.assertEqual(self.client.get(f'/groups/{self.group}/join/').status_code, 405)
        self.assertEqual(self.client.post('/groups/99999/join/').status_code, 404)
        c = Client(enforce_csrf_checks=True)
        c.cookies.update(self.client.cookies)
        self.assertEqual(c.post(f'/groups/{self.group}/join/').status_code, 403)

    def test_the_only_admin_cannot_leave_while_others_remain(self):
        execute("INSERT INTO user_group (userid, group_id) VALUES (%s, %s)", self.me['userid'], self.group)
        login(self.admin).post(f'/groups/{self.group}/leave/')
        self.assertEqual(role_in(self.admin, self.group), 'admin')

    def test_the_sole_member_cannot_leave(self):
        login(self.admin).post(f'/groups/{self.group}/leave/')
        self.assertEqual(role_in(self.admin, self.group), 'admin')

    def test_two_admins_leaving_at_once_leave_one_behind(self):
        other = make_user('other')
        execute("INSERT INTO user_group (userid, group_id, role) VALUES (%s, %s, 'admin')", other['userid'], self.group)
        results = []
        threads = [threading.Thread(target=lambda u=u: results.append(groups.leave_group(u['userid'], self.group)))
                   for u in (self.admin, other)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(results), ['left', 'only_member'])
        self.assertEqual(count('SELECT COUNT(*) AS n FROM user_group WHERE group_id = %s', self.group), 1)

    def test_eight_simultaneous_joins_make_one_membership(self):
        results = []
        threads = [threading.Thread(target=lambda: results.append(groups.join_group(self.me['userid'], self.group)))
                   for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results.count('joined'), 1)
        self.assertEqual(count('SELECT COUNT(*) AS n FROM user_group WHERE userid = %s', self.me['userid']), 1)


class CreateGroupTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me = make_user('me')
        self.client = login(self.me)

    def test_create_stores_trimmed_text_and_makes_the_creator_admin(self):
        r = self.client.post('/groups/new/', {'group_name': '  Test <b>Club</b> ', 'description': 'About <i>us</i>',
                                              'is_private': 'on', 'interests': [str(INTERESTS[0])]})
        gid = one('SELECT group_id FROM grouptable')['group_id']
        self.assertEqual((r.status_code, r['Location']), (302, f'/groups/{gid}/'))
        row = one('SELECT * FROM grouptable WHERE group_id = %s', gid)
        self.assertEqual((row['group_name'], row['is_private'], row['created_by']),
                         ('Test <b>Club</b>', True, self.me['userid']))
        self.assertEqual(role_in(self.me, gid), 'admin')
        self.assertEqual(count('SELECT COUNT(*) AS n FROM group_interest WHERE group_id = %s', gid), 1)
        html = self.client.get(f'/groups/{gid}/').content.decode()
        self.assertIn('&lt;b&gt;Club&lt;/b&gt;', html)
        self.assertNotIn('<b>Club</b>', html)

    def test_invalid_groups_are_refused(self):
        for data in ({'group_name': '  '}, {'group_name': 'n' * 101}, {'group_name': 'ok', 'description': 'd' * 501},
                     {'group_name': 'ok', 'interests': ['9999']}):
            self.assertEqual(self.client.post('/groups/new/', data).status_code, 200, data)
        self.assertEqual(count('SELECT COUNT(*) AS n FROM grouptable'), 0)


class PostsAndCommentsTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me = make_user('me')
        self.pal = make_user('pal')
        self.boss = make_user('boss')
        self.group = make_group('Club', creator=self.boss, members=[self.me, self.pal])
        self.client = login(self.me)
        self.url = f'/groups/{self.group}/'

    def test_feed_is_newest_first_with_comments(self):
        old = make_post(self.group, self.pal, 'old')
        new = make_post(self.group, self.pal, 'new')
        make_comment(old, self.me)
        html = self.client.get(self.url).content.decode()
        self.assertEqual([int(i) for i in re.findall(r'action="/groups/post/(\d+)/comment/"', html)], [new, old])
        self.assertEqual(len(re.findall(r'class="comment"', html)), 1)
        self.assertIn('class="member-list"', html)

    def test_post_is_stored_trimmed_and_shown_escaped(self):
        r = self.client.post(self.url + 'post/', {'content': '  hi <script>alert(1)</script>  ', 'next': self.url})
        self.assertEqual((r.status_code, r['Location']), (302, self.url))
        self.assertEqual(one('SELECT content FROM grouppost')['content'], 'hi <script>alert(1)</script>')
        html = self.client.get(self.url).content.decode()
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', html)
        self.assertNotIn('<script>alert(1)', html)

    def test_invalid_posts_and_comments_are_refused(self):
        post = make_post(self.group, self.pal)
        for value in ('   ', 'x' * 1001):
            self.client.post(self.url + 'post/', {'content': value})
        self.client.post(f'/groups/post/{post}/comment/', {'content': 'y' * 501})
        self.assertEqual(count('SELECT COUNT(*) AS n FROM grouppost'), 1)
        self.assertEqual(count('SELECT COUNT(*) AS n FROM groupcomment'), 0)

    def test_comment_is_stored_and_escaped(self):
        post = make_post(self.group, self.pal)
        self.client.post(f'/groups/post/{post}/comment/', {'content': 'Nice <b>one</b>', 'next': self.url})
        self.assertEqual(one('SELECT content FROM groupcomment')['content'], 'Nice <b>one</b>')
        self.assertIn('&lt;b&gt;one&lt;/b&gt;', self.client.get(self.url).content.decode())

    def test_non_members_cannot_post(self):
        stranger = login(make_user('stranger'))
        stranger.post(self.url + 'post/', {'content': 'x'})
        self.assertEqual(count('SELECT COUNT(*) AS n FROM grouppost'), 0)

    def test_people_delete_only_their_own_posts_and_comments(self):
        post = make_post(self.group, self.me)
        comment = make_comment(post, self.me)
        pal = login(self.pal)
        pal.post(f'/groups/post/{post}/delete/')
        pal.post(f'/groups/comment/{comment}/delete/')
        self.assertEqual(count('SELECT COUNT(*) AS n FROM grouppost'), 1)
        self.assertEqual(count('SELECT COUNT(*) AS n FROM groupcomment'), 1)
        self.assertEqual(self.client.get(f'/groups/post/{post}/delete/').status_code, 405)
        self.client.post(f'/groups/comment/{comment}/delete/')
        self.client.post(f'/groups/post/{post}/delete/')
        self.assertEqual(count('SELECT COUNT(*) AS n FROM grouppost'), 0)

    def test_group_admins_moderate_other_peoples_posts_and_comments(self):
        post = make_post(self.group, self.me)
        comment = make_comment(post, self.pal)
        boss = login(self.boss)
        boss.post(f'/groups/comment/{comment}/delete/')
        self.assertEqual(count('SELECT COUNT(*) AS n FROM groupcomment'), 0)
        boss.post(f'/groups/post/{post}/delete/')
        self.assertEqual(count('SELECT COUNT(*) AS n FROM grouppost'), 0)

    @mock.patch('apps.groups.views.GROUP_WRITE_RATE_WINDOW', 10 ** 7)  # a window that cannot roll over mid-test, even on a slow computer
    def test_posting_is_limited_to_ten_a_minute(self):
        cache.clear()
        for i in range(14):
            self.client.post(self.url + 'post/', {'content': f'spam {i}'})
        self.assertEqual(count("SELECT COUNT(*) AS n FROM grouppost WHERE content LIKE 'spam%%'"), 10)


class GroupAdminToolsTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.admin = make_user('boss')
        self.m1, self.m2, self.m3 = (make_user(f'mem{i}') for i in range(3))
        self.out = make_user('out')
        self.pub = make_group('Pub', creator=self.admin, members=[self.m1, self.m2])
        self.priv = make_group('Priv', private=True, creator=self.admin, members=[self.m1, self.m2])
        self.adm, self.mem, self.outc = login(self.admin), login(self.m1), login(self.out)

    def test_pages_need_login_and_the_right_role(self):
        for url in (f'/groups/{self.pub}/edit/', f'/groups/{self.pub}/delete/', f'/groups/{self.pub}/members/'):
            self.assertEqual(Client().get(url).status_code, 302)
        self.assertEqual(self.mem.get(f'/groups/{self.pub}/edit/').status_code, 302)
        self.assertEqual(self.mem.get(f'/groups/{self.pub}/delete/').status_code, 302)
        self.assertEqual(self.adm.get(f'/groups/{self.pub}/edit/').status_code, 200)
        self.assertEqual(self.adm.get(f'/groups/{self.pub}/delete/').status_code, 200)
        for page in ('edit', 'members', 'delete'):
            self.assertEqual(self.outc.get(f'/groups/{self.priv}/{page}/').status_code, 404, page)

    def test_members_cannot_edit_but_admins_can(self):
        self.mem.post(f'/groups/{self.pub}/edit/', {'group_name': 'Hacked', 'description': 'x'})
        self.assertEqual(one('SELECT group_name FROM grouptable WHERE group_id = %s', self.pub)['group_name'], 'Pub')
        r = self.adm.post(f'/groups/{self.pub}/edit/', {'group_name': 'Pub', 'description': 'new desc',
                                                       'interests': [1, 2], 'is_private': 'on'})
        row = one('SELECT description, is_private FROM grouptable WHERE group_id = %s', self.pub)
        self.assertEqual((r.status_code, row['description'], row['is_private']), (302, 'new desc', True))
        self.assertEqual(count('SELECT COUNT(*) AS n FROM group_interest WHERE group_id = %s', self.pub), 2)
        self.assertEqual(self.adm.post(f'/groups/{self.pub}/edit/', {'group_name': '  '}).status_code, 200)
        self.assertIn('new desc', self.adm.get(f'/groups/{self.pub}/edit/').content.decode())

    def test_members_page_shows_actions_to_admins_only(self):
        self.assertIn('Make admin', self.adm.get(f'/groups/{self.pub}/members/').content.decode())
        html = self.mem.get(f'/groups/{self.pub}/members/').content.decode()
        self.assertNotIn('Make admin', html)
        self.assertNotIn('Remove', html)

    def test_members_page_is_paged_at_fifteen(self):
        big = make_group('Big', creator=self.admin, members=[make_user(f'x{i:02d}') for i in range(30)])
        html = self.adm.get(f'/groups/{big}/members/').content.decode()
        self.assertEqual(html.count('<tr>') - 1, 15)
        self.assertEqual(self.adm.get(f'/groups/{big}/members/?page=3').content.decode().count('<tr>') - 1, 1)

    def test_promote_and_demote(self):
        self.adm.post(f'/groups/{self.pub}/members/{self.m1["userid"]}/role/', {'role': 'admin'})
        self.assertEqual(role_in(self.m1, self.pub), 'admin')
        self.assertEqual(self.mem.get(f'/groups/{self.pub}/edit/').status_code, 200)
        self.adm.post(f'/groups/{self.pub}/members/{self.m1["userid"]}/role/', {'role': 'member'})
        self.assertEqual(role_in(self.m1, self.pub), 'member')
        self.adm.post(f'/groups/{self.pub}/members/{self.m2["userid"]}/role/', {'role': 'bogus'})
        self.assertEqual(role_in(self.m2, self.pub), 'member')

    def test_admins_cannot_demote_or_remove_themselves(self):
        self.adm.post(f'/groups/{self.pub}/members/{self.admin["userid"]}/role/', {'role': 'member'})
        self.adm.post(f'/groups/{self.pub}/members/{self.admin["userid"]}/remove/')
        self.assertEqual(role_in(self.admin, self.pub), 'admin')

    def test_members_and_outsiders_cannot_change_roles_or_remove_anyone(self):
        target = self.m2['userid']
        self.mem.post(f'/groups/{self.pub}/members/{target}/role/', {'role': 'admin'})
        self.mem.post(f'/groups/{self.pub}/members/{target}/remove/')
        self.outc.post(f'/groups/{self.priv}/members/{target}/remove/')
        self.assertEqual(role_in(self.m2, self.pub), 'member')
        self.assertEqual(role_in(self.m2, self.priv), 'member')
        self.assertEqual(self.adm.get(f'/groups/{self.pub}/members/{target}/remove/').status_code, 405)

    def test_remove_member(self):
        self.adm.post(f'/groups/{self.pub}/members/{self.m2["userid"]}/remove/')
        self.assertIsNone(role_in(self.m2, self.pub))

    def test_two_admins_acting_on_each_other_at_once_leave_an_admin(self):
        other = make_user('other')
        execute("INSERT INTO user_group (userid, group_id, role) VALUES (%s, %s, 'admin')", other['userid'], self.pub)
        a1, a2 = login(self.admin), login(other)
        threads = [threading.Thread(target=lambda: a1.post(f'/groups/{self.pub}/members/{other["userid"]}/remove/')),
                   threading.Thread(target=lambda: a2.post(f'/groups/{self.pub}/members/{self.admin["userid"]}/remove/'))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertGreaterEqual(count("SELECT COUNT(*) AS n FROM user_group WHERE group_id = %s AND role = 'admin'",
                                      self.pub), 1)

    def test_adding_friends_to_a_private_group(self):
        add = lambda name: self.adm.post(f'/groups/{self.priv}/members/add/', {'username': name})
        self.assertIn('Add a friend', self.adm.get(f'/groups/{self.priv}/members/').content.decode())
        self.assertNotIn('Add a friend', self.adm.get(f'/groups/{self.pub}/members/').content.decode())
        add('out')
        self.assertIsNone(role_in(self.out, self.priv), 'non-friends are refused')
        befriend(self.admin, self.out)
        add('OUT')
        self.assertEqual(role_in(self.out, self.priv), 'member')
        add('out')
        self.assertEqual(count('SELECT COUNT(*) AS n FROM user_group WHERE userid = %s AND group_id = %s',
                               self.out['userid'], self.priv), 1)
        self.assertEqual(login(self.out).get(f'/groups/{self.priv}/').status_code, 200)
        add('no_such_user')
        add('')

    def test_restricted_friends_cannot_be_added_and_members_cannot_add(self):
        bad = make_user('shanto', is_restricted=True)
        befriend(self.admin, bad)
        self.adm.post(f'/groups/{self.priv}/members/add/', {'username': 'shanto'})
        self.assertIsNone(role_in(bad, self.priv))
        befriend(self.m1, self.out)
        self.mem.post(f'/groups/{self.priv}/members/add/', {'username': 'out'})
        self.assertIsNone(role_in(self.out, self.priv))
        befriend(self.admin, self.out)
        self.adm.post(f'/groups/{self.pub}/members/add/', {'username': 'out'})
        self.assertIsNone(role_in(self.out, self.pub), 'public groups use Join, not Add')

    def test_delete_group_needs_the_typed_name_and_removes_everything(self):
        post = make_post(self.pub, self.m1)
        make_comment(post, self.m2)
        url = f'/groups/{self.pub}/delete/'
        self.mem.post(url, {'confirm_name': 'Pub'})
        self.adm.post(url, {'confirm_name': 'wrong'})
        self.assertEqual(count('SELECT COUNT(*) AS n FROM grouptable WHERE group_id = %s', self.pub), 1)
        self.adm.post(url, {'confirm_name': 'Pub'})
        self.assertEqual(count('SELECT COUNT(*) AS n FROM grouptable WHERE group_id = %s', self.pub), 0)
        self.assertEqual(count('SELECT COUNT(*) AS n FROM grouppost'), 0)
        self.assertEqual(count('SELECT COUNT(*) AS n FROM groupcomment'), 0)
        self.assertEqual(count('SELECT COUNT(*) AS n FROM user_group WHERE group_id = %s', self.pub), 0)