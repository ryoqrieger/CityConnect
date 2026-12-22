"""Reports: filing rules, what a person may report, the admin queue, reporter feedback and the upgrade file."""
import re
from pathlib import Path
from unittest import mock

from django.conf import settings

from apps.core.components import (DB_TABLES, NOTIFICATION_TYPES, REPORT_DETAILS_MAX, REPORT_KINDS, REPORT_NOTE_MAX)
from apps.core.db import db_cursor
from apps.core.utils import local_now
from apps.notifications.factory import notification_factory
from tests.base import (DBTestCase, execute, login, make_comment, make_event, make_group, make_post, make_user, one, q,
                        reset_rate_limits)

SCHEMA_DIR = Path(settings.BASE_DIR) / 'schema'
SCHEMA = (SCHEMA_DIR / 'schema.sql').read_text(encoding='utf-8')
UPGRADE = (SCHEMA_DIR / 'upgrade_sprint9.sql').read_text(encoding='utf-8')
ADMIN = '/admin-panel/'


def reports():
    return q('SELECT * FROM report ORDER BY report_id')


class ReportCase(DBTestCase):
    """A small world: reporter `rita`, author `sam`, a public group with a post, a comment and an event."""

    def setUp(self):
        super().setUp()
        self.rita = make_user('rita')
        self.sam = make_user('sam')
        self.admin = make_user('boss', is_admin=True)
        self.group = make_group('Cyclists', creator=self.sam, members=[self.rita], description='We ride')
        self.post = make_post(self.group, self.sam, 'buy my cheap watches now')
        self.comment = make_comment(self.post, self.sam, 'rude words here')
        self.event = make_event(self.group, self.sam, 'Sunday ride')
        self.client = login(self.rita)

    def url(self, kind, target_id):
        return f'/report/{kind}/{target_id}/'

    def file(self, kind, target_id, reason='spam', details='', client=None, follow=False, **extra):
        return (client or self.client).post(self.url(kind, target_id),
                                            {'reason': reason, 'details': details, **extra}, follow=follow)

    def targets(self):
        return {'user': self.sam['userid'], 'post': self.post, 'comment': self.comment, 'group': self.group,
                'event': self.event}


class FilingTests(ReportCase):
    def test_login_is_needed(self):
        from django.test import Client
        response = Client().get(self.url('user', self.sam['userid']))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response['Location'])

    def test_unknown_kind_and_missing_target_are_404(self):
        self.assertEqual(self.client.get(self.url('mail', 1)).status_code, 404)
        self.assertEqual(self.client.get(self.url('post', 99999)).status_code, 404)
        self.assertEqual(self.client.post(self.url('banana', 1), {'reason': 'spam'}).status_code, 404)

    def test_every_kind_can_be_reported_and_the_form_opens(self):
        self.assertEqual(set(REPORT_KINDS), {'user', 'post', 'comment', 'group', 'event'})
        for kind, target_id in self.targets().items():
            self.assertEqual(self.client.get(self.url(kind, target_id)).status_code, 200, kind)

    def test_filing_stores_a_snapshot_and_thanks_the_person(self):
        response = self.file('post', self.post, 'spam', 'looks like an advert', follow=True)
        self.assertContains(response, 'Thank you')
        row = reports()[0]
        self.assertEqual((row['reporter_id'], row['target_type'], row['target_id'], row['status']),
                         (self.rita['userid'], 'post', self.post, 'open'))
        self.assertEqual((row['reason'], row['details']), ('spam', 'looks like an advert'))
        self.assertEqual((row['reported_user_id'], row['reported_name'], row['reporter_name']),
                         (self.sam['userid'], 'sam', 'rita'))
        self.assertIn('cheap watches', row['target_excerpt'])

    def test_each_kind_gets_a_report_row(self):
        for kind, target_id in self.targets().items():
            self.file(kind, target_id)
        self.assertEqual([r['target_type'] for r in reports()], ['user', 'post', 'comment', 'group', 'event'])
        self.assertTrue(all(r['reported_user_id'] == self.sam['userid'] for r in reports()))

    def test_nobody_can_report_their_own_things(self):
        mine = login(self.sam)
        for kind, target_id in self.targets().items():
            if kind == 'user':
                target_id = self.sam['userid']
            response = mine.post(self.url(kind, target_id), {'reason': 'spam'}, follow=True)
            self.assertContains(response, 'cannot report your own', msg_prefix=kind)
        self.assertEqual(reports(), [])

    def test_a_reason_is_required_and_must_be_a_known_one(self):
        self.assertEqual(self.file('post', self.post, reason='').status_code, 200)
        self.assertEqual(self.file('post', self.post, reason='because').status_code, 200)
        self.assertEqual(reports(), [])

    def test_details_have_a_maximum_length(self):
        too_long = self.file('post', self.post, details='x' * (REPORT_DETAILS_MAX + 1))
        self.assertEqual(too_long.status_code, 200)
        self.assertEqual(reports(), [])
        self.file('post', self.post, details='x' * REPORT_DETAILS_MAX)
        self.assertEqual(len(reports()), 1)

    def test_reporting_the_same_thing_twice_keeps_one_open_report(self):
        self.file('post', self.post)
        response = self.file('post', self.post, follow=True)
        self.assertContains(response, 'already reported')
        self.assertEqual(len(reports()), 1)

    def test_after_a_report_is_closed_the_person_can_report_again(self):
        self.file('post', self.post)
        execute_close = "UPDATE report SET status = 'dismissed'"
        with db_cursor(commit=True) as cur:
            cur.execute(execute_close)
        self.file('post', self.post)
        self.assertEqual(sorted(r['status'] for r in reports()), ['dismissed', 'open'])

    def test_two_people_can_both_report_the_same_thing(self):
        other = make_user('olive')
        execute('INSERT INTO user_group (userid, group_id, role) VALUES (%s, %s, %s)', other['userid'], self.group, 'member')
        self.file('post', self.post)
        self.file('post', self.post, client=login(other))
        self.assertEqual(len(reports()), 2)

    @mock.patch('apps.reports.views.REPORT_RATE_MAX', 2)
    @mock.patch('apps.reports.views.REPORT_RATE_WINDOW', 10 ** 7)
    def test_there_is_a_daily_limit_and_duplicates_do_not_use_it_up(self):
        reset_rate_limits()
        self.file('post', self.post)
        self.file('post', self.post)                              # duplicate: free
        self.file('comment', self.comment)
        blocked = self.file('group', self.group)
        self.assertContains(blocked, 'a lot of reports')
        self.assertEqual(len(reports()), 2)

    def test_the_next_address_is_only_followed_when_it_is_on_this_site(self):
        good = self.file('post', self.post, next=f'/groups/{self.group}/')
        self.assertEqual(good['Location'], f'/groups/{self.group}/')
        reset_rate_limits()
        with db_cursor(commit=True) as cur:
            cur.execute('DELETE FROM report')
        bad = self.file('post', self.post, next='https://evil.example/')
        self.assertNotIn('evil.example', bad['Location'])


class VisibilityTests(ReportCase):
    def test_a_private_group_and_what_is_inside_it_stay_hidden_from_outsiders(self):
        secret = make_group('Secret', private=True, creator=self.sam)
        post = make_post(secret, self.sam, 'hidden words')
        comment = make_comment(post, self.sam, 'hidden comment')
        event = make_event(secret, self.sam, 'Hidden meetup')
        for kind, target_id in (('group', secret), ('post', post), ('comment', comment), ('event', event)):
            self.assertEqual(self.client.get(self.url(kind, target_id)).status_code, 404, kind)
            self.assertEqual(self.file(kind, target_id).status_code, 404, kind)
        self.assertEqual(reports(), [])

    def test_members_of_a_private_group_can_report_inside_it(self):
        secret = make_group('Secret', private=True, creator=self.sam, members=[self.rita])
        post = make_post(secret, self.sam, 'hidden words')
        self.assertEqual(self.client.get(self.url('post', post)).status_code, 200)
        self.file('post', post)
        self.assertEqual(len(reports()), 1)

    def test_a_restricted_person_cannot_be_reported(self):
        gone = make_user('gone', is_restricted=True)
        self.assertEqual(self.client.get(self.url('user', gone['userid'])).status_code, 404)

    def test_the_form_never_shows_more_than_the_page_it_came_from(self):
        page = self.client.get(self.url('post', self.post)).content.decode()
        self.assertIn('cheap watches', page)
        self.assertNotIn(self.sam['username'] + '@example.com', page)


class ButtonTests(ReportCase):
    def test_report_buttons_show_for_other_peoples_things(self):
        group_page = self.client.get(f'/groups/{self.group}/').content.decode()
        self.assertIn(self.url('post', self.post), group_page)
        self.assertIn(self.url('comment', self.comment), group_page)
        self.assertIn(self.url('group', self.group), group_page)
        self.assertIn(self.url('event', self.event), self.client.get(f'/events/{self.event}/').content.decode())
        self.assertIn(self.url('user', self.sam['userid']),
                      self.client.get(f'/profile/{self.sam["userid"]}/').content.decode())

    def test_report_buttons_do_not_show_for_your_own_things(self):
        mine = login(self.sam)
        group_page = mine.get(f'/groups/{self.group}/').content.decode()
        self.assertNotIn(self.url('post', self.post), group_page)
        self.assertNotIn(self.url('comment', self.comment), group_page)
        self.assertNotIn(self.url('event', self.event), mine.get(f'/events/{self.event}/').content.decode())
        self.assertNotIn(self.url('user', self.sam['userid']),
                         mine.get(f'/profile/{self.sam["userid"]}/').content.decode())


class QueueTests(ReportCase):
    def setUp(self):
        super().setUp()
        self.admin_client = login(self.admin)

    def open_all(self):
        for kind, target_id in self.targets().items():
            self.file(kind, target_id)
        return [r['report_id'] for r in reports()]

    def test_only_administrators_can_open_the_queue(self):
        ids = self.open_all()
        for path in (f'{ADMIN}reports/', f'{ADMIN}reports/{ids[0]}/'):
            self.assertEqual(self.client.get(path).status_code, 403)
        from django.test import Client
        self.assertEqual(Client().get(f'{ADMIN}reports/').status_code, 302)
        self.assertEqual(self.client.post(f'{ADMIN}reports/{ids[0]}/', {'decision': 'resolve'}).status_code, 403)
        self.assertEqual(one('SELECT status FROM report WHERE report_id = %s', ids[0])['status'], 'open')

    def test_open_reports_are_listed_oldest_first_and_the_other_filters_work(self):
        ids = self.open_all()
        page = self.admin_client.get(f'{ADMIN}reports/').content.decode()
        positions = [page.index(f'/reports/{i}/') for i in ids]
        self.assertEqual(positions, sorted(positions))
        with db_cursor(commit=True) as cur:
            cur.execute("UPDATE report SET status = 'resolved' WHERE report_id = %s", (ids[0],))
        self.assertNotIn(f'/reports/{ids[0]}/', self.admin_client.get(f'{ADMIN}reports/').content.decode())
        resolved = self.admin_client.get(f'{ADMIN}reports/?status=resolved').content.decode()
        self.assertIn(f'/reports/{ids[0]}/', resolved)
        everything = self.admin_client.get(f'{ADMIN}reports/?status=all').content.decode()
        for i in ids:
            self.assertIn(f'/reports/{i}/', everything)

    def test_filters_by_kind_search_and_bad_values(self):
        ids = self.open_all()
        only_posts = self.admin_client.get(f'{ADMIN}reports/?kind=post').content.decode()
        self.assertIn(f'/reports/{ids[1]}/', only_posts)
        self.assertNotIn(f'/reports/{ids[0]}/', only_posts)
        found = self.admin_client.get(f'{ADMIN}reports/?q=Cyclists').content.decode()
        self.assertIn(f'/reports/{ids[3]}/', found)
        self.assertEqual(self.admin_client.get(f'{ADMIN}reports/?status=zzz&kind=zzz&page=abc').status_code, 200)

    def test_the_queue_is_paged(self):
        with db_cursor(commit=True) as cur:
            for n in range(30):
                cur.execute("""INSERT INTO report (reporter_id, reporter_name, target_type, target_id, target_label,
                                                   reason) VALUES (%s, 'rita', 'user', %s, %s, 'spam')""",
                            (self.rita['userid'], 1000 + n, f'person {n}'))
        first = self.admin_client.get(f'{ADMIN}reports/').content.decode()
        second = self.admin_client.get(f'{ADMIN}reports/?page=2').content.decode()
        self.assertIn('person 0', first)
        self.assertNotIn('person 0', second)
        self.assertIn('person 29', second)

    def test_the_detail_page_shows_the_snapshot_and_the_ways_to_act(self):
        self.file('post', self.post, 'harassment', 'please check')
        report_id = reports()[0]['report_id']
        page = self.admin_client.get(f'{ADMIN}reports/{report_id}/').content.decode()
        for text in ('cheap watches', 'rita', 'sam', 'please check', 'Harassment'):
            self.assertIn(text, page)
        self.assertIn(f'{ADMIN}posts/{self.post}/delete/', page)
        self.assertEqual(self.admin_client.get(f'{ADMIN}reports/99999/').status_code, 404)

    def test_the_detail_page_still_works_after_the_content_is_gone(self):
        self.file('post', self.post)
        with db_cursor(commit=True) as cur:
            cur.execute('DELETE FROM grouppost WHERE post_id = %s', (self.post,))
        report_id = reports()[0]['report_id']
        page = self.admin_client.get(f'{ADMIN}reports/{report_id}/')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'cheap watches')

    def test_resolving_closes_the_report_logs_it_and_thanks_the_reporter(self):
        self.file('post', self.post)
        report_id = reports()[0]['report_id']
        response = self.admin_client.post(f'{ADMIN}reports/{report_id}/', {'decision': 'resolve', 'note': 'warned him'})
        self.assertEqual(response.status_code, 302)
        row = reports()[0]
        self.assertEqual((row['status'], row['reviewed_by'], row['reviewed_name'], row['admin_note']),
                         ('resolved', self.admin['userid'], 'boss', 'warned him'))
        self.assertIsNotNone(row['reviewed_at'])
        log = q("SELECT * FROM admin_log WHERE action = 'resolve_report'")
        self.assertEqual((len(log), log[0]['target_type'], log[0]['target_id'], log[0]['details']),
                         (1, 'report', report_id, 'warned him'))
        note = q("SELECT * FROM notification WHERE notif_type = 'report_reviewed'")
        self.assertEqual([n['recipient_id'] for n in note], [self.rita['userid']])
        self.assertNotIn('boss', note[0]['message'])
        self.assertNotIn('warned him', note[0]['message'])

    def test_dismissing_works_the_same_way(self):
        self.file('user', self.sam['userid'])
        report_id = reports()[0]['report_id']
        self.admin_client.post(f'{ADMIN}reports/{report_id}/', {'decision': 'dismiss'})
        self.assertEqual(reports()[0]['status'], 'dismissed')
        self.assertEqual(len(q("SELECT 1 FROM admin_log WHERE action = 'dismiss_report'")), 1)
        self.assertEqual(len(q("SELECT 1 FROM notification WHERE notif_type = 'report_reviewed'")), 1)

    def test_a_closed_report_cannot_be_closed_twice(self):
        self.file('post', self.post)
        report_id = reports()[0]['report_id']
        self.admin_client.post(f'{ADMIN}reports/{report_id}/', {'decision': 'resolve'})
        response = self.admin_client.post(f'{ADMIN}reports/{report_id}/', {'decision': 'dismiss'}, follow=True)
        self.assertContains(response, 'already closed')
        self.assertEqual(reports()[0]['status'], 'resolved')
        self.assertEqual(len(q("SELECT 1 FROM admin_log WHERE target_type = 'report'")), 1)

    def test_an_unknown_decision_and_a_too_long_note_change_nothing(self):
        self.file('post', self.post)
        report_id = reports()[0]['report_id']
        self.assertEqual(self.admin_client.post(f'{ADMIN}reports/{report_id}/', {'decision': 'ban'}).status_code, 404)
        too_long = self.admin_client.post(f'{ADMIN}reports/{report_id}/',
                                          {'decision': 'resolve', 'note': 'n' * (REPORT_NOTE_MAX + 1)})
        self.assertEqual(too_long.status_code, 200)
        self.assertEqual(reports()[0]['status'], 'open')

    def test_a_reporter_who_is_also_the_admin_is_not_notified_about_themselves(self):
        execute('INSERT INTO user_group (userid, group_id, role) VALUES (%s, %s, %s)',
                self.admin['userid'], self.group, 'member')
        self.file('post', self.post, client=self.admin_client)
        report_id = reports()[0]['report_id']
        self.admin_client.post(f'{ADMIN}reports/{report_id}/', {'decision': 'resolve'})
        self.assertEqual(q("SELECT 1 FROM notification WHERE notif_type = 'report_reviewed'"), [])

    def test_a_deleted_reporter_leaves_the_report_and_nobody_is_notified(self):
        self.file('post', self.post)
        with db_cursor(commit=True) as cur:
            cur.execute('DELETE FROM users WHERE userid = %s', (self.rita['userid'],))
        row = reports()[0]
        self.assertIsNone(row['reporter_id'])
        self.assertEqual(row['reporter_name'], 'rita')
        self.admin_client.post(f'{ADMIN}reports/{row["report_id"]}/', {'decision': 'resolve'})
        self.assertEqual(reports()[0]['status'], 'resolved')
        self.assertEqual(q("SELECT 1 FROM notification WHERE notif_type = 'report_reviewed'"), [])

    def test_the_dashboard_counts_open_reports(self):
        self.open_all()
        self.assertContains(self.admin_client.get(ADMIN), 'Open reports')
        from apps.adminpanel import repository
        self.assertEqual(repository.get_stats(local_now().date())['open_reports'], 5)
        report_id = reports()[0]['report_id']
        self.admin_client.post(f'{ADMIN}reports/{report_id}/', {'decision': 'resolve'})
        self.assertEqual(repository.get_stats(local_now().date())['open_reports'], 4)


class AutoCloseTests(ReportCase):
    def setUp(self):
        super().setUp()
        self.admin_client = login(self.admin)
        self.olive = make_user('olive')
        execute('INSERT INTO user_group (userid, group_id, role) VALUES (%s, %s, %s)',
                self.olive['userid'], self.group, 'member')

    def both_report(self, kind, target_id):
        self.file(kind, target_id)
        self.file(kind, target_id, client=login(self.olive))

    def test_deleting_the_post_finishes_every_open_report_about_it(self):
        self.both_report('post', self.post)
        self.file('comment', self.comment)
        self.admin_client.post(f'{ADMIN}posts/{self.post}/delete/', {'reason': 'spam'})
        by_type = {(r['target_type'], r['status']) for r in reports()}
        self.assertEqual(by_type, {('post', 'resolved'), ('comment', 'open')})
        self.assertEqual(len(q("SELECT 1 FROM admin_log WHERE action = 'resolve_report'")), 2)
        self.assertEqual(sorted(n['recipient_id'] for n in
                                q("SELECT * FROM notification WHERE notif_type = 'report_reviewed'")),
                         sorted([self.rita['userid'], self.olive['userid']]))

    def test_each_kind_of_delete_closes_its_reports(self):
        for kind, target_id, plural in (('comment', self.comment, 'comments'), ('event', self.event, 'events'),
                                        ('group', self.group, 'groups')):
            self.file(kind, target_id)
            data = {'reason': 'bad'}
            if kind == 'group':
                data['confirm_name'] = 'Cyclists'
            self.admin_client.post(f'{ADMIN}{plural}/{target_id}/delete/', data)
            self.assertEqual(one('SELECT status FROM report WHERE target_type = %s', kind)['status'], 'resolved', kind)

    def test_restricting_the_person_closes_their_open_reports(self):
        self.both_report('user', self.sam['userid'])
        self.admin_client.post(f'{ADMIN}users/{self.sam["userid"]}/restrict/')
        self.assertEqual({r['status'] for r in reports()}, {'resolved'})

    def test_other_user_actions_leave_reports_open(self):
        self.file('user', self.sam['userid'])
        self.admin_client.post(f'{ADMIN}users/{self.sam["userid"]}/make-admin/')
        self.assertEqual(reports()[0]['status'], 'open')

    def test_a_failed_delete_leaves_the_report_open(self):
        self.file('group', self.group)
        self.admin_client.post(f'{ADMIN}groups/{self.group}/delete/', {'confirm_name': 'wrong name'})
        self.assertEqual(reports()[0]['status'], 'open')
        self.assertIsNotNone(one('SELECT 1 AS x FROM grouptable WHERE group_id = %s', self.group))

    def test_an_owner_deleting_their_own_post_keeps_the_report_for_the_admins(self):
        self.file('post', self.post)
        with db_cursor(commit=True) as cur:
            cur.execute('DELETE FROM grouppost WHERE post_id = %s', (self.post,))
        row = reports()[0]
        self.assertEqual(row['status'], 'open')
        self.assertIn('cheap watches', row['target_excerpt'])

    def test_closing_reports_never_breaks_the_delete_itself(self):
        self.file('post', self.post)
        with mock.patch('apps.adminpanel.views.reports_repository.resolve_open_for_target',
                        side_effect=RuntimeError('boom')):
            self.admin_client.post(f'{ADMIN}posts/{self.post}/delete/', {'reason': 'spam'})
        self.assertIsNone(one('SELECT 1 AS x FROM grouppost WHERE post_id = %s', self.post))


class NotificationTypeTests(DBTestCase):
    def test_the_new_type_is_known_everywhere(self):
        self.assertIn('report_reviewed', NOTIFICATION_TYPES)
        self.assertIn('report_reviewed', notification_factory.types)
        self.assertIn("'report_reviewed'", SCHEMA)
        self.assertIn("'report_reviewed'", UPGRADE)

    def test_the_message_says_what_happened_without_naming_anyone(self):
        resolved = notification_factory.create('report_reviewed', 3, label='Sunday ride', outcome='resolved')
        dismissed = notification_factory.create('report_reviewed', 3, label='Sunday ride', outcome='dismissed')
        self.assertIn('Sunday ride', resolved.message)
        self.assertNotEqual(resolved.message, dismissed.message)
        self.assertTrue(resolved.url.startswith('/'))

    def test_the_notification_page_shows_the_new_badge(self):
        rita = make_user('rita')
        client = login(rita)
        from apps.notifications.services import notify
        notify('report_reviewed', rita['userid'], label='Sunday ride', outcome='resolved')
        self.assertContains(client.get('/notifications/'), 'Report')


class UpgradeFileTests(DBTestCase):
    def test_the_report_table_and_its_indexes_are_in_both_files(self):
        for text in (SCHEMA, UPGRADE):
            self.assertRegex(text, r'CREATE TABLE (IF NOT EXISTS )?report\b')
            for name in ('report_one_open_idx', 'report_queue_idx', 'report_target_idx'):
                self.assertRegex(text, rf'CREATE (UNIQUE )?INDEX (IF NOT EXISTS )?{name}\b', name)

    def test_report_is_a_known_table_and_in_the_reset_list(self):
        self.assertIn('report', DB_TABLES)
        self.assertTrue(one("SELECT to_regclass('public.report') AS t")['t'])

    def test_the_upgrade_file_never_removes_data(self):
        body = re.sub(r'--.*', '', UPGRADE).replace('ON DELETE SET NULL', '').replace('ON DELETE CASCADE', '')
        for word in ('TRUNCATE', 'DELETE', 'UPDATE', 'DROP TABLE', 'DROP COLUMN'):
            self.assertNotRegex(body, rf'\b{word}\b', word)

    def test_running_the_upgrade_file_twice_changes_nothing_and_keeps_data(self):
        rita = make_user('rita')
        with db_cursor(commit=True) as cur:
            cur.execute("""INSERT INTO report (reporter_id, reporter_name, target_type, target_id, target_label, reason)
                           VALUES (%s, 'rita', 'user', 5, 'someone', 'spam')""", (rita['userid'],))
        for _ in range(2):
            with db_cursor(commit=True) as cur:
                cur.execute(UPGRADE)
        self.assertEqual(one('SELECT COUNT(*) AS n FROM report')['n'], 1)
        self.assertEqual(one('SELECT COUNT(*) AS n FROM users')['n'], 1)

    def test_the_database_itself_refuses_bad_values_and_a_second_open_report(self):
        from psycopg2 import errors
        rita = make_user('rita')
        sql = """INSERT INTO report (reporter_id, reporter_name, target_type, target_id, target_label, reason, status)
                 VALUES (%s, 'rita', %s, 5, 'x', %s, %s)"""
        for args in ((rita['userid'], 'mail', 'spam', 'open'), (rita['userid'], 'user', 'meh', 'open'),
                     (rita['userid'], 'user', 'spam', 'pending')):
            with self.assertRaises(errors.CheckViolation, msg=args):
                with db_cursor(commit=True) as cur:
                    cur.execute(sql, args)
        with db_cursor(commit=True) as cur:
            cur.execute(sql, (rita['userid'], 'user', 'spam', 'open'))
        with self.assertRaises(errors.UniqueViolation):
            with db_cursor(commit=True) as cur:
                cur.execute(sql, (rita['userid'], 'user', 'spam', 'open'))


class DetailNotesTests(ReportCase):
    def test_an_empty_action_card_explains_why_for_an_administrator(self):
        other_admin = make_user('chief', is_admin=True)
        self.file('user', other_admin['userid'])
        report_id = reports()[0]['report_id']
        page = login(self.admin).get(f'{ADMIN}reports/{report_id}/').content.decode()
        self.assertIn('is an administrator', page)
        self.assertNotIn('Restrict this person', page)