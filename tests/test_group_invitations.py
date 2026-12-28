"""Sprint 11: private groups invite friends, and nobody is added without saying yes."""
import json
import threading
from pathlib import Path

from apps.core.components import DB_TABLES, GROUP_INVITE_RATE_MAX
from apps.groups import invitations

from .base import (DBTestCase, apply_upgrades, befriend, execute, login, make_group, make_user, one, q, role_in)

UPGRADE = (Path(__file__).resolve().parent.parent / 'schema' / 'upgrade_sprint11.sql').read_text(encoding='utf-8')


def waiting():
    return q('SELECT COUNT(*) AS n FROM group_invite')[0]['n']


def notices(user):
    return [r['message'] for r in q("SELECT message FROM notification WHERE recipient_id = %s "
                                    "AND notif_type = 'group_invite'", user['userid'])]


class Base(DBTestCase):
    def setUp(self):
        super().setUp()
        self.boss, self.pal, self.member = make_user('boss'), make_user('pal'), make_user('member')
        befriend(self.boss, self.pal)
        self.group = make_group('Secret', private=True, creator=self.boss, members=[self.member])
        self.admin = login(self.boss)

    def url(self, tail):
        return f'/groups/{self.group}/{tail}'

    def invite(self, name='pal', client=None, follow=False):
        return (client or self.admin).post(self.url('members/invite/'), {'username': name}, follow=follow)

    def answer(self, user, word):
        return login(user).post(self.url(f'invitation/{word}/'), follow=True)

    def invitations_page(self, user):
        return login(user).get('/groups/').content.decode()


class SendingTests(Base):
    def test_inviting_does_not_add_and_tells_the_friend(self):
        self.invite('PAL')
        self.assertIsNone(role_in(self.pal, self.group))
        self.assertEqual(waiting(), 1)
        self.assertEqual(notices(self.pal), ['boss invited you to join "Secret".'])
        page = self.invitations_page(self.pal)
        self.assertIn('Invitations', page)
        self.assertIn('boss invited you', page)
        self.assertEqual(login(self.pal).get(self.url('')).status_code, 404, 'still hidden until accepted')

    def test_a_second_invite_is_not_sent_twice(self):
        self.invite()
        response = self.invite(follow=True)
        self.assertIn('already has an invitation waiting', response.content.decode())
        self.assertEqual(len(notices(self.pal)), 1)

    def test_who_can_be_invited(self):
        stranger = make_user('stranger')
        bad = make_user('shanto', is_restricted=True)
        befriend(self.boss, bad)
        befriend(self.boss, self.member)
        for name in ('stranger', 'shanto', 'member', 'boss', 'no_such_user', ''):
            self.invite(name)
        self.assertEqual(waiting(), 0)
        self.assertEqual(notices(stranger) + notices(bad) + notices(self.member), [])

    def test_only_admins_of_private_groups_can_invite(self):
        befriend(self.member, self.pal)
        self.invite(client=login(self.member))
        public = make_group('Open', creator=self.boss)
        self.admin.post(f'/groups/{public}/members/invite/', {'username': 'pal'})
        self.assertEqual(self.invite(client=login(make_user('out'))).status_code, 404)
        self.assertEqual(waiting(), 0)

    def test_the_old_direct_add_is_gone(self):
        self.assertEqual(self.admin.post(self.url('members/add/'), {'username': 'pal'}).status_code, 404)
        self.assertIsNone(role_in(self.pal, self.group))

    def test_admins_see_the_waiting_list(self):
        self.invite()
        html = self.admin.get(self.url('members/')).content.decode()
        self.assertIn('Invite a friend', html)
        self.assertIn('Waiting for an answer', html)
        self.assertNotIn('Waiting for an answer', login(self.member).get(self.url('members/')).content.decode())

    def test_inviting_is_rate_limited(self):
        for i in range(GROUP_INVITE_RATE_MAX):
            self.invite('nobody')
        self.assertIn('too fast', self.invite(follow=True).content.decode())
        self.assertEqual(waiting(), 0)


class AnsweringTests(Base):
    def setUp(self):
        super().setUp()
        self.invite()

    def test_accepting_joins_as_a_member(self):
        response = self.answer(self.pal, 'accept')
        self.assertEqual(role_in(self.pal, self.group), 'member')
        self.assertEqual(response.redirect_chain[-1][0], self.url(''))
        self.assertEqual(waiting(), 0)
        self.assertNotIn('boss invited you', self.invitations_page(self.pal))

    def test_declining_removes_it_and_tells_nobody(self):
        before = q('SELECT COUNT(*) AS n FROM notification')[0]['n']
        self.answer(self.pal, 'decline')
        self.assertIsNone(role_in(self.pal, self.group))
        self.assertEqual(waiting(), 0)
        self.assertEqual(q('SELECT COUNT(*) AS n FROM notification')[0]['n'], before)
        self.answer(self.pal, 'accept')
        self.assertIsNone(role_in(self.pal, self.group))

    def test_cancelling_and_who_may_cancel(self):
        tail = f'members/invite/{self.pal["userid"]}/cancel/'
        login(self.member).post(self.url(tail))
        self.assertEqual(waiting(), 1)
        self.admin.post(self.url(tail))
        self.assertEqual(waiting(), 0)
        self.answer(self.pal, 'accept')
        self.assertIsNone(role_in(self.pal, self.group))

    def test_somebody_else_cannot_use_the_invitation(self):
        other = make_user('other')
        befriend(self.boss, other)
        self.answer(other, 'accept')
        self.answer(other, 'decline')
        self.assertIsNone(role_in(other, self.group))
        self.assertEqual(waiting(), 1)

    def test_get_requests_change_nothing(self):
        client = login(self.pal)
        for word in ('accept', 'decline'):
            self.assertEqual(client.get(self.url(f'invitation/{word}/')).status_code, 405)
        self.assertEqual(waiting(), 1)

    def assert_dead(self):
        self.assertNotIn('boss invited you', self.invitations_page(self.pal))
        self.answer(self.pal, 'accept')
        self.assertIsNone(role_in(self.pal, self.group))

    def test_it_dies_when_the_friendship_ends(self):
        execute('DELETE FROM friendship')
        self.assert_dead()

    def test_it_dies_when_the_sender_is_no_longer_an_admin(self):
        execute("UPDATE user_group SET role = 'member' WHERE userid = %s", self.boss['userid'])
        self.assert_dead()

    def test_it_dies_when_the_group_becomes_public(self):
        execute('UPDATE grouptable SET is_private = FALSE')
        self.assert_dead()

    def test_another_admin_can_invite_again_after_the_sender_steps_down(self):
        execute("UPDATE user_group SET role = 'admin' WHERE userid = %s", self.member['userid'])
        execute("UPDATE user_group SET role = 'member' WHERE userid = %s", self.boss['userid'])
        befriend(self.member, self.pal)
        self.invite(client=login(self.member))
        self.assertIn('member invited you', self.invitations_page(self.pal))

    def test_a_block_removes_it_for_good(self):
        for blocker, blocked in ((self.pal, self.boss), (self.boss, self.pal)):
            execute('DELETE FROM friendship')
            execute('DELETE FROM user_block')
            befriend(self.boss, self.pal)
            self.invite()
            login(blocker).post(f'/social/block/{blocked["userid"]}/')
            self.assertEqual(waiting(), 0)

    def test_accepting_twice_at_once_joins_once(self):
        results = []
        threads = [threading.Thread(target=lambda: results.append(
            invitations.accept(self.pal['userid'], self.group))) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(results), ['accepted'] + ['gone'] * 4)

    def test_deleting_the_group_or_an_account_removes_it(self):
        execute('DELETE FROM users WHERE userid = %s', self.pal['userid'])
        self.assertEqual(waiting(), 0)
        other = make_user('other')
        befriend(self.boss, other)
        self.invite('other')
        execute('DELETE FROM grouptable WHERE group_id = %s', self.group)
        self.assertEqual(waiting(), 0)

    def test_both_sides_find_it_in_their_data_download(self):
        for user, direction, person in ((self.pal, 'received', 'boss'), (self.boss, 'sent', 'pal')):
            client = login(user)
            response = client.post('/settings/download/')
            data = json.loads(b''.join(response) if response.streaming else response.content)
            row = data['group_invitations'][0]
            self.assertEqual((row['group'], row['direction'], row['other_person']), ('Secret', direction, person))


class SchemaTests(Base):
    def test_the_upgrade_creates_the_table_and_can_run_twice(self):
        self.assertIn('group_invite', DB_TABLES)
        execute('DROP TABLE group_invite')
        apply_upgrades(UPGRADE)
        self.invite()
        self.assertEqual(waiting(), 1)
        self.assertEqual(len(notices(self.pal)), 1)