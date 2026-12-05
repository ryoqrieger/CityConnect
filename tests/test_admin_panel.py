"""Admin panel: dashboard numbers, user control, moderation deletes, notifications and the activity log."""
import re
import threading
from unittest import mock

from django.core.cache import cache

from apps.adminpanel import repository
from tests.base import (DBTestCase, befriend, login, make_comment, make_event, make_group, make_post, make_user,
                        one, q)

BASE = '/admin-panel/'


def is_restricted(user):
    return one('SELECT is_restricted FROM users WHERE userid = %s', user['userid'])['is_restricted']


def is_admin(user):
    return one('SELECT is_admin FROM users WHERE userid = %s', user['userid'])['is_admin']


def logs():
    return q('SELECT * FROM admin_log ORDER BY log_id')


class AdminTestCase(DBTestCase):
    def setUp(self):
        super().setUp()
        self.admin = make_user('boss', is_admin=True)
        self.ac = login(self.admin)


class DashboardTests(AdminTestCase):
    def test_the_cards_match_the_database(self):
        a, b = make_user('a'), make_user('b', is_restricted=True)
        befriend(a, b)
        g = make_group('G', creator=a)
        make_event(g, a, 'E', days=2)
        make_event(g, a, 'Old', days=-2)
        p = make_post(g, a)
        make_comment(p, a)
        html = self.ac.get(BASE).content.decode()

        def card(label):
            return int(re.search(r'stat-number">(\d+)</p><p class="stat-label">' + re.escape(label), html).group(1))
        self.assertEqual((card('Users'), card('Restricted'), card('Admins'), card('Groups'), card('Group posts'),
                          card('Comments'), card('Ratings')), (3, 1, 1, 1, 1, 1, 0))
        self.assertEqual(card('Events'), 2)
        self.assertIn('1 upcoming', html)
        self.assertEqual(card('New this week'), 3)

    def test_the_panel_is_for_admins_only(self):
        member = login(make_user('m'))
        for page in ('', 'users/', 'groups/', 'events/', 'posts/', 'comments/', 'ratings/', 'activity/'):
            self.assertEqual(member.get(BASE + page).status_code, 403, page)
        self.assertEqual(self.client.get(BASE).status_code, 302)
        self.assertEqual(self.ac.get(BASE + 'groups/').status_code, 200)


class UserListTests(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.r = make_user('rita', email='rita@x.com', is_restricted=True)
        self.other = make_user('omar', email='omar@x.com')

    def names(self, query):
        return re.findall(r'class="table-user"[^>]*>.*?<strong>([^<]+)</strong>', self.ac.get(BASE + 'users/' + query).content.decode(), re.S) or \
            [n for n in ('boss', 'rita', 'omar') if f'>{n}<' in self.ac.get(BASE + 'users/' + query).content.decode()]

    def test_filters_and_search(self):
        self.assertEqual(sorted(self.names('')), ['boss', 'omar', 'rita'])
        self.assertEqual(self.names('?filter=restricted'), ['rita'])
        self.assertEqual(self.names('?filter=admins'), ['boss'])
        self.assertEqual(self.names('?q=omar%40x'), ['omar'])
        self.assertEqual(self.names('?q=%25'), [])
        self.assertEqual(self.ac.get(BASE + 'users/?filter=zzz&page=x').status_code, 200)

    def test_paging_twenty_a_page(self):
        for i in range(25):
            make_user(f'bulk{i:02d}')
        page = self.ac.get(BASE + 'users/').content.decode()
        page2 = self.ac.get(BASE + 'users/?page=2').content.decode()
        on_one = set(re.findall(r'/admin-panel/users/(\d+)/', page))
        on_two = set(re.findall(r'/admin-panel/users/(\d+)/', page2))
        self.assertEqual((len(on_one), len(on_two)), (20, 7))
        self.assertFalse(on_one & on_two)


class UserActionTests(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.t = make_user('target')
        self.tc = login(self.t)

    def act(self, user, action, client=None):
        return (client or self.ac).post(f'{BASE}users/{user["userid"]}/{action}/', follow=True).content.decode()

    def test_confirm_pages_change_nothing(self):
        for action in ('restrict', 'unrestrict', 'make-admin', 'remove-admin'):
            self.assertEqual(self.ac.get(f'{BASE}users/{self.t["userid"]}/{action}/').status_code, 200)
        self.assertEqual(self.ac.get(f'{BASE}users/{self.t["userid"]}/explode/').status_code, 404)
        self.assertEqual(self.ac.get(f'{BASE}users/99999999/restrict/').status_code, 404)
        self.assertFalse(is_restricted(self.t))

    def test_members_cannot_act(self):
        before = (is_restricted(self.admin), is_admin(self.admin))
        self.assertEqual(self.tc.post(f'{BASE}users/{self.admin["userid"]}/restrict/').status_code, 403)
        self.assertEqual(self.tc.post(f'{BASE}users/{self.t["userid"]}/make-admin/').status_code, 403)
        self.assertEqual(before, (False, True))
        self.assertFalse(is_admin(self.t))

    def test_restrict_locks_the_person_out_at_once_and_unrestrict_lets_them_back(self):
        self.assertIn('target is now restricted', self.act(self.t, 'restrict'))
        self.assertTrue(is_restricted(self.t))
        self.assertEqual(self.tc.get('/dashboard/').status_code, 302, 'existing session is dropped')
        self.assertIn('Lift', self.ac.get(f'{BASE}users/{self.t["userid"]}/unrestrict/').content.decode())
        self.assertIn('target can sign in again', self.act(self.t, 'unrestrict'))
        self.assertEqual(login(self.t).get('/dashboard/').status_code, 200)

    def test_repeating_an_action_is_harmless(self):
        self.act(self.t, 'restrict')
        self.assertIn('Nothing to change', self.act(self.t, 'restrict'))
        self.assertEqual(len([entry for entry in logs() if entry['action'] == 'restrict_user']), 1)

    def test_promote_and_demote(self):
        self.assertIn('is now an administrator', self.act(self.t, 'make-admin'))
        self.assertEqual(login(self.t).get(BASE).status_code, 200, 'new admin gets in without signing in again')
        self.assertIn('no longer an administrator', self.act(self.t, 'remove-admin'))
        self.assertEqual(self.tc.get(BASE).status_code, 403)

    def test_the_guards(self):
        self.assertIn('cannot change your own account', self.act(self.admin, 'restrict'))
        self.assertIn('cannot change your own account', self.act(self.admin, 'remove-admin'))
        second = make_user('second', is_admin=True)
        self.assertIn('Remove admin rights first', self.act(second, 'restrict'))
        self.assertFalse(is_restricted(second))
        bad = make_user('bad', is_restricted=True)
        self.assertIn('Lift the restriction first', self.act(bad, 'make-admin'))
        self.assertFalse(is_admin(bad))
        self.assertEqual(self.ac.post(f'{BASE}users/99999999/restrict/').status_code, 404)

    def test_two_admins_cannot_remove_each_other_at_the_same_time(self):
        second = make_user('second', is_admin=True)
        outcomes = []
        gate = threading.Barrier(2)

        def go(actor, target):
            gate.wait()
            outcomes.append(repository.apply_user_action(actor['userid'], target['userid'], 'remove-admin'))
        threads = [threading.Thread(target=go, args=(self.admin, second)), threading.Thread(target=go, args=(second, self.admin))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(one('SELECT COUNT(*) AS n FROM users WHERE is_admin')['n'], 1)
        self.assertEqual(sorted(outcomes), ['done', 'last_admin'])

    @mock.patch('apps.adminpanel.views.ADMIN_ACTION_RATE_WINDOW', 10 ** 7)  # a window that cannot roll over mid-test, even on a slow computer
    def test_actions_are_limited_to_thirty_a_minute(self):
        cache.clear()
        texts = [self.act(self.t, 'restrict' if i % 2 == 0 else 'unrestrict') for i in range(31)]
        self.assertIn('too fast', texts[30])

    def test_every_action_is_logged_with_who_and_whom(self):
        self.act(self.t, 'restrict')
        self.act(self.t, 'unrestrict')
        self.act(self.t, 'make-admin')
        self.act(self.t, 'remove-admin')
        got = logs()
        self.assertEqual([e['action'] for e in got], ['restrict_user', 'unrestrict_user', 'make_admin', 'remove_admin'])
        self.assertTrue(all((e['admin_id'], e['admin_name'], e['target_type'], e['target_id']) ==
                            (self.admin['userid'], 'boss', 'user', self.t['userid']) for e in got))


class ModerationTests(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.owner, self.other = make_user('owner'), make_user('other')
        self.group = make_group('Hikers', creator=self.owner, members=[self.other])
        self.post = make_post(self.group, self.owner, 'Hello trail')
        self.comment = make_comment(self.post, self.other, 'Nice one')
        self.event = make_event(self.group, self.owner, 'Summit', going=[self.other])

    def delete(self, kind, pk, **data):
        return self.ac.post(f'{BASE}{kind}/{pk}/delete/', data, follow=True).content.decode()

    def notes(self, user):
        return q("SELECT * FROM notification WHERE recipient_id = %s AND notif_type = 'content_removed'", user['userid'])

    def test_lists_show_content_and_search_filters(self):
        self.assertIn('Hikers', self.ac.get(BASE + 'groups/').content.decode())
        self.assertNotIn('Hikers', self.ac.get(BASE + 'groups/?q=zzz').content.decode())
        self.assertNotIn('Hikers', self.ac.get(BASE + 'groups/?filter=private').content.decode())
        self.assertIn('Summit', self.ac.get(BASE + 'events/').content.decode())
        self.assertNotIn('Summit', self.ac.get(BASE + 'events/?filter=past').content.decode())
        self.assertIn('Hello trail', self.ac.get(BASE + 'posts/').content.decode())
        self.assertIn('Nice one', self.ac.get(BASE + 'comments/?q=other').content.decode())
        self.assertEqual(self.ac.get(BASE + 'ratings/').status_code, 200)

    def test_confirm_pages_do_not_delete(self):
        for kind, pk in (('groups', self.group), ('events', self.event), ('posts', self.post), ('comments', self.comment)):
            self.assertEqual(self.ac.get(f'{BASE}{kind}/{pk}/delete/').status_code, 200, kind)
        self.assertEqual(one('SELECT COUNT(*) AS n FROM grouptable')['n'], 1)
        self.assertEqual(self.ac.get(f'{BASE}groups/99999999/delete/').status_code, 404)
        self.assertEqual(self.ac.get(f'{BASE}nonsense/1/delete/').status_code, 404)

    def test_members_cannot_delete(self):
        c = login(self.owner)
        self.assertEqual(c.post(f'{BASE}posts/{self.post}/delete/').status_code, 403)
        self.assertIsNotNone(one('SELECT 1 AS x FROM grouppost'))

    def test_group_needs_the_typed_name(self):
        self.assertIn('did not match', self.delete('groups', self.group, confirm_name='nope'))
        self.assertIsNotNone(one('SELECT 1 AS x FROM grouptable'))
        self.assertIn('group was deleted', self.delete('groups', self.group, confirm_name='Hikers'))
        for table in ('grouptable', 'grouppost', 'groupcomment', 'event', 'event_participation', 'user_group'):
            self.assertEqual(one(f'SELECT COUNT(*) AS n FROM {table}')['n'], 0, table)

    def test_deleting_a_group_tells_its_creator_with_the_reason(self):
        self.delete('groups', self.group, confirm_name='Hikers', reason='Spam group')
        got = self.notes(self.owner)
        self.assertEqual(len(got), 1)
        self.assertIn('Hikers', got[0]['message'])
        self.assertIn('Reason: Spam group', got[0]['message'])
        self.assertEqual(self.notes(self.admin), [])

    def test_deleting_a_post_tells_the_author_only_and_takes_its_comments(self):
        self.assertIn('post was deleted', self.delete('posts', self.post))
        self.assertEqual(len(self.notes(self.owner)), 1)
        self.assertEqual(self.notes(self.other), [])
        self.assertIsNone(one('SELECT 1 AS x FROM groupcomment'))

    def test_deleting_a_comment_and_an_event(self):
        self.delete('comments', self.comment)
        self.assertIsNone(one('SELECT 1 AS x FROM groupcomment'))
        self.assertIsNotNone(one('SELECT 1 AS x FROM grouppost'))
        self.assertEqual(len(self.notes(self.other)), 1)
        self.delete('events', self.event)
        self.assertIsNone(one('SELECT 1 AS x FROM event'))
        self.assertEqual(one('SELECT COUNT(*) AS n FROM event_participation')['n'], 0)
        self.assertIsNotNone(one('SELECT 1 AS x FROM grouptable'))

    def test_deleting_a_rating_removes_only_that_rating_and_tells_the_person_who_wrote_it(self):
        befriend(self.owner, self.other)
        login(self.owner).post(f'/ratings/{self.other["userid"]}/', {'rating': '1', 'comments': 'rude'})
        self.assertIn('rude', self.ac.get(BASE + 'ratings/?filter=low').content.decode())
        r = self.ac.post(f'{BASE}ratings/{self.owner["userid"]}/{self.other["userid"]}/delete/', {'reason': 'abuse'}, follow=True)
        self.assertIn('rating was deleted', r.content.decode())
        self.assertEqual(one('SELECT COUNT(*) AS n FROM user_rating')['n'], 0)
        self.assertEqual(len(self.notes(self.owner)), 1, 'the author of the rating is told')
        self.assertEqual(self.notes(self.other), [])

    def test_an_admin_deleting_their_own_content_is_not_notified(self):
        mine = make_post(self.group, self.admin, 'admin post')
        self.delete('posts', mine)
        self.assertEqual(self.notes(self.admin), [])

    def test_deleting_twice_gives_not_found_and_notifies_once(self):
        self.delete('comments', self.comment)
        self.assertEqual(self.ac.post(f'{BASE}comments/{self.comment}/delete/').status_code, 404)
        self.assertEqual(len(self.notes(self.other)), 1)

    def test_open_redirects_are_refused(self):
        r = self.ac.post(f'{BASE}comments/{self.comment}/delete/', {'next': 'https://evil.example/'})
        self.assertEqual(r['Location'], f'{BASE}comments/')


class ActivityLogTests(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.owner = make_user('owner')
        self.group = make_group('Hikers', creator=self.owner)

    def test_deletes_are_logged_with_reason_and_survive_the_content(self):
        p = make_post(self.group, self.owner, 'bad words')
        self.ac.post(f'{BASE}posts/{p}/delete/', {'reason': 'Rude'})
        e = logs()[0]
        self.assertEqual((e['action'], e['target_type'], e['target_id'], e['details'], e['admin_name']),
                         ('delete_post', 'post', p, 'Rude', 'boss'))
        html = self.ac.get(BASE + 'activity/').content.decode()
        self.assertIn('Deleted a post', html)
        self.assertIn('Rude', html)

    def test_filters_search_and_paging(self):
        t = make_user('target')
        self.ac.post(f'{BASE}users/{t["userid"]}/restrict/')
        p = make_post(self.group, self.owner, 'x')
        self.ac.post(f'{BASE}posts/{p}/delete/')
        self.assertIn('Deleted a post', self.ac.get(BASE + 'activity/?filter=post').content.decode())
        self.assertNotIn('Restricted a user', self.ac.get(BASE + 'activity/?filter=post').content.decode())
        self.assertIn('Restricted a user', self.ac.get(BASE + 'activity/?q=target').content.decode())
        self.assertEqual(self.ac.get(BASE + 'activity/?type=zzz&page=x').status_code, 200)

    def test_the_log_keeps_the_admins_name_when_the_admin_is_deleted(self):
        p = make_post(self.group, self.owner)
        self.ac.post(f'{BASE}posts/{p}/delete/')
        from tests.base import execute
        execute('DELETE FROM users WHERE userid = %s', self.admin['userid'])
        e = logs()[0]
        self.assertEqual((e['admin_id'], e['admin_name']), (None, 'boss'))

    def test_a_failing_log_never_blocks_the_action(self):
        p = make_post(self.group, self.owner)
        with mock.patch('apps.adminpanel.activity.db_cursor', side_effect=RuntimeError('log down')):
            r = self.ac.post(f'{BASE}posts/{p}/delete/', follow=True)
        self.assertIn('post was deleted', r.content.decode())
        self.assertIsNone(one('SELECT 1 AS x FROM grouppost'))
        self.assertEqual(logs(), [])

    def test_long_details_are_cut_to_fit(self):
        p = make_post(self.group, self.owner)
        self.ac.post(f'{BASE}posts/{p}/delete/', {'reason': 'r' * 500})
        self.assertLessEqual(len(logs()[0]['details']), 250)