"""Sprint 11: handing a group over, stepping down, and never leaving a group without an admin."""
import threading
from io import StringIO
from pathlib import Path

from django.core.management import call_command

from apps.accounts import account_repository
from apps.core.utils import local_now
from apps.groups import repository as groups

from .base import DBTestCase, apply_upgrades, execute, login, make_group, make_user, one, q, role_in

UPGRADE = (Path(__file__).resolve().parent.parent / 'schema' / 'upgrade_sprint11.sql').read_text(encoding='utf-8')


def joined_days_ago(user, group_id, days):
    execute("UPDATE user_group SET joined_at = NOW() - %s * INTERVAL '1 day' WHERE userid = %s AND group_id = %s",
            days, user['userid'], group_id)


def notices(user):
    return [r['message'] for r in q("SELECT message FROM notification WHERE recipient_id = %s "
                                    "AND notif_type = 'group_admin'", user['userid'])]


def run_together(*actions):
    threads = [threading.Thread(target=a) for a in actions]
    for t in threads:
        t.start()
    for t in threads:
        t.join()


class Base(DBTestCase):
    def setUp(self):
        super().setUp()
        self.boss, self.old, self.new = make_user('boss'), make_user('older'), make_user('newer')
        self.group = make_group('Chess', creator=self.boss, members=[self.new, self.old])
        joined_days_ago(self.old, self.group, 10)
        joined_days_ago(self.new, self.group, 1)

    def url(self, tail):
        return f'/groups/{self.group}/{tail}'

    def handover(self, client, target):
        return client.post(self.url(f'members/{target["userid"]}/handover/'))


class HandOverTests(Base):
    def test_the_only_admin_picks_a_successor_and_leaves(self):
        response = self.handover(login(self.boss), self.new)
        self.assertEqual(response['Location'], '/groups/')
        self.assertIsNone(role_in(self.boss, self.group))
        self.assertEqual(role_in(self.new, self.group), 'admin')
        self.assertEqual(role_in(self.old, self.group), 'member')
        self.assertEqual(notices(self.new), ['You are now an admin of "Chess".'])
        self.assertEqual(notices(self.boss), [])

    def test_it_works_in_a_private_group(self):
        execute('UPDATE grouptable SET is_private = TRUE WHERE group_id = %s', self.group)
        client = login(self.boss)
        self.handover(client, self.old)
        self.assertEqual(role_in(self.old, self.group), 'admin')
        self.assertEqual(client.get(self.url('')).status_code, 404)

    def test_members_outsiders_and_get_requests_are_refused(self):
        outsider = make_user('out')
        for actor in (self.old, outsider):
            self.handover(login(actor), self.new)
        self.assertEqual(login(self.boss).get(self.url(f'members/{self.new["userid"]}/handover/')).status_code, 405)
        self.assertEqual(role_in(self.boss, self.group), 'admin')
        self.assertEqual(role_in(self.new, self.group), 'member')
        self.assertEqual(notices(self.new), [])

    def test_bad_targets_change_nothing(self):
        outsider = make_user('out')
        execute('UPDATE users SET is_restricted = TRUE WHERE userid = %s', self.new['userid'])
        client = login(self.boss)
        for target in (self.boss, outsider, self.new):
            self.handover(client, target)
        self.assertEqual(role_in(self.boss, self.group), 'admin')
        self.assertEqual(role_in(self.new, self.group), 'member')
        self.assertIsNone(role_in(outsider, self.group))

    def test_the_button_shows_only_to_the_only_admin(self):
        boss = login(self.boss)
        html = boss.get(self.url('members/')).content.decode()
        self.assertEqual(html.count('Hand over and leave'), 2)
        self.assertNotIn('Step down', html)
        self.assertNotIn('Hand over and leave', login(self.old).get(self.url('members/')).content.decode())
        execute("UPDATE user_group SET role = 'admin' WHERE userid = %s", self.old['userid'])
        html = boss.get(self.url('members/')).content.decode()
        self.assertNotIn('Hand over and leave', html)
        self.assertIn('Step down', html)

    def test_leaving_as_the_only_admin_points_to_the_new_button(self):
        response = login(self.boss).post(self.url('leave/'), follow=True)
        self.assertIn('Hand over and leave', response.content.decode())
        self.assertEqual(role_in(self.boss, self.group), 'admin')


class StepDownTests(Base):
    def test_an_admin_steps_down_when_there_is_another(self):
        execute("UPDATE user_group SET role = 'admin' WHERE userid = %s", self.old['userid'])
        login(self.boss).post(self.url('step-down/'))
        self.assertEqual(role_in(self.boss, self.group), 'member')
        self.assertEqual(role_in(self.old, self.group), 'admin')

    def test_the_only_admin_cannot_step_down(self):
        login(self.boss).post(self.url('step-down/'))
        self.assertEqual(role_in(self.boss, self.group), 'admin')

    def test_two_admins_stepping_down_at_once_leave_one(self):
        execute("UPDATE user_group SET role = 'admin' WHERE userid = %s", self.old['userid'])
        results = []
        run_together(*[lambda u=u: results.append(groups.step_down(u['userid'], self.group))
                       for u in (self.boss, self.old)])
        self.assertEqual(sorted(results), ['done', 'only_admin'])

    def test_making_someone_an_admin_tells_them_once(self):
        client = login(self.boss)
        for _ in range(2):
            client.post(self.url(f'members/{self.old["userid"]}/role/'), {'role': 'admin'})
        self.assertEqual(len(notices(self.old)), 1)
        client.post(self.url(f'members/{self.old["userid"]}/role/'), {'role': 'member'})
        self.assertEqual(len(notices(self.old)), 1)


class DeleteAccountTests(Base):
    def delete(self, user):
        return login(user).post('/settings/delete/', {'username': user['username'], 'password': user['password']})

    def test_the_longest_standing_member_takes_over(self):
        self.delete(self.boss)
        self.assertEqual(role_in(self.old, self.group), 'admin')
        self.assertEqual(role_in(self.new, self.group), 'member')
        self.assertEqual(notices(self.old), ['You are now an admin of "Chess".'])
        self.assertEqual(notices(self.new), [])

    def test_suspended_members_are_passed_over(self):
        execute('UPDATE users SET is_restricted = TRUE WHERE userid = %s', self.old['userid'])
        self.delete(self.boss)
        self.assertEqual(role_in(self.new, self.group), 'admin')
        self.assertEqual(role_in(self.old, self.group), 'member')

    def test_nothing_changes_while_another_admin_remains(self):
        execute("UPDATE user_group SET role = 'admin' WHERE userid = %s", self.new['userid'])
        self.delete(self.boss)
        self.assertEqual(role_in(self.old, self.group), 'member')
        self.assertEqual(notices(self.old), [])

    def test_the_delete_page_names_the_successor(self):
        alone = make_group('Solo', creator=self.boss)
        html = login(self.boss).get('/settings/delete/').content.decode()
        self.assertIn('<strong>Chess</strong>: older becomes the admin', html)
        self.assertIn('<strong>Solo</strong>: nobody is left to take over', html)
        self.assertNotIn('Groups that need a new admin', login(self.old).get('/settings/delete/').content.decode())
        self.assertIsNotNone(one('SELECT 1 AS x FROM grouptable WHERE group_id = %s', alone))

    def test_two_admins_deleting_at_once_still_leave_an_admin(self):
        execute("UPDATE user_group SET role = 'admin' WHERE userid = %s", self.new['userid'])
        results = []
        run_together(*[lambda u=u: results.append(account_repository.delete_account(u['userid'], local_now()))
                       for u in (self.boss, self.new)])
        self.assertEqual([r['status'] for r in results], ['deleted', 'deleted'])
        self.assertEqual(role_in(self.old, self.group), 'admin')


class EmptyAndOrphanedGroupTests(Base):
    def orphan(self):
        execute("UPDATE user_group SET role = 'member' WHERE group_id = %s", self.group)

    def test_first_person_into_an_empty_public_group_becomes_admin(self):
        execute('DELETE FROM user_group WHERE group_id = %s', self.group)
        visitor = make_user('visitor')
        response = login(visitor).post(self.url('join/'), follow=True)
        self.assertEqual(role_in(visitor, self.group), 'admin')
        self.assertIn('you are its admin now', response.content.decode())
        self.assertEqual(len(notices(visitor)), 1)

    def test_joining_an_orphaned_group_promotes_the_longest_standing_member(self):
        self.orphan()
        visitor = make_user('visitor')
        login(visitor).post(self.url('join/'))
        self.assertEqual(role_in(visitor, self.group), 'member')
        self.assertEqual(role_in(self.old, self.group), 'admin')

    def test_two_people_joining_an_empty_group_give_one_admin(self):
        execute('DELETE FROM user_group WHERE group_id = %s', self.group)
        people = [make_user(f'p{i}') for i in range(6)]
        run_together(*[lambda u=u: groups.join_group(u['userid'], self.group) for u in people])
        self.assertEqual(one("SELECT COUNT(*) AS n FROM user_group WHERE group_id = %s AND role = 'admin'",
                             self.group)['n'], 1)

    def test_the_command_fixes_only_orphaned_groups_and_is_safe_to_repeat(self):
        healthy = make_group('Fine', creator=self.boss, members=[self.old])
        make_group('Empty')
        self.orphan()
        joined_days_ago(self.boss, self.group, 30)
        for expected in ('1 group(s)', '0 group(s)'):
            out = StringIO()
            call_command('fix_groups_without_admin', stdout=out)
            self.assertIn(expected, out.getvalue())
        self.assertEqual(role_in(self.boss, self.group), 'admin')
        self.assertEqual(role_in(self.old, healthy), 'member')
        self.assertEqual(len(notices(self.boss)), 1)


class UpgradeFileTests(Base):
    def test_it_allows_the_new_notification_and_can_run_twice(self):
        execute('ALTER TABLE notification DROP CONSTRAINT notification_notif_type_check')
        apply_upgrades(UPGRADE, UPGRADE)
        execute("INSERT INTO notification (recipient_id, notif_type, message, url) VALUES (%s, 'group_admin', 'm', '/')",
                self.old['userid'])

    def test_it_only_adds_things(self):
        for word in ('TRUNCATE', 'DELETE FROM', 'DROP TABLE', 'DROP COLUMN', 'UPDATE '):
            self.assertNotIn(word, UPGRADE.upper())