"""Account settings: hub, change email, sign out everywhere, download my data, delete my account."""
import json
import re
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core import mail
from django.test import Client

from apps.accounts import email_change
from apps.accounts.repository import get_session_user
from apps.core.components import DATA_EXPORT_RATE_MAX, DB_TABLES, NOTIFICATION_TYPES
from apps.notifications.factory import notification_factory
from tests.base import (apply_upgrades, PASSWORD, DBTestCase, are_friends, befriend, execute, login, make_comment, make_event,
                        make_group, make_mail, make_post, make_user, one, q, reset_rate_limits)
from tests.test_request_connection import CountConnections

SCHEMA_DIR = Path(settings.BASE_DIR) / 'schema'
SCHEMA = (SCHEMA_DIR / 'schema.sql').read_text(encoding='utf-8')
UPGRADE = (SCHEMA_DIR / 'upgrade_sprint9.sql').read_text(encoding='utf-8')


def code_from(message):
    return re.search(r'\b(\d{6})\b', message.body).group(1)


def exists(user):
    return one('SELECT 1 AS x FROM users WHERE userid = %s', user['userid']) is not None


class Base(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me = make_user('mina', interests=(1, 2))
        self.pal = make_user('pal', interests=(1, 2))
        self.c = login(self.me)
        mail.outbox.clear()

    def email_of(self, user):
        return one('SELECT email FROM users WHERE userid = %s', user['userid'])['email']

    def request_change(self, new='mina.new@example.com', password=PASSWORD, client=None):
        return (client or self.c).post('/settings/email/', {'new_email': new, 'password': password})


class HubTests(Base):
    def test_login_required(self):
        for url in ('/settings/', '/settings/email/', '/settings/email/verify/', '/settings/delete/'):
            self.assertEqual(Client().get(url).status_code, 302, url)

    def test_hub_shows_every_section(self):
        html = self.c.get('/settings/').content.decode()
        for needle in ('/change-password/', '/settings/email/', '/privacy/', '/settings/sign-out-everywhere/',
                       '/settings/download/', '/settings/delete/', 'mina@example.com'):
            self.assertIn(needle, html, needle)

    def test_sidebar_item_is_highlighted_on_every_settings_page(self):
        for url in ('/settings/', '/change-password/', '/privacy/', '/settings/email/', '/settings/delete/'):
            html = self.c.get(url).content.decode()
            self.assertRegex(html, r'(?s)<a[^>]*href="/settings/"[^>]*active|<a[^>]*active[^>]*href="/settings/"', url)

    def test_hub_is_read_only_and_one_connection(self):
        before = q('SELECT COUNT(*) AS n FROM users')[0]['n']
        with CountConnections() as counter:
            self.assertEqual(self.c.get('/settings/').status_code, 200)
        self.assertEqual(len(counter.opened), 1)
        self.assertEqual(q('SELECT COUNT(*) AS n FROM users')[0]['n'], before)

    def test_hub_mentions_a_waiting_email_change(self):
        self.request_change()
        html = self.c.get('/settings/').content.decode()
        self.assertIn('m***@example.com', html)
        self.assertIn('waiting for its code', html)

    def test_state_changing_pages_refuse_get(self):
        for url in ('/settings/sign-out-everywhere/', '/settings/download/', '/settings/email/resend/',
                    '/settings/email/cancel/'):
            self.assertEqual(self.c.get(url).status_code, 405, url)

    def test_csrf_is_enforced(self):
        c = Client(enforce_csrf_checks=True)
        c.cookies.update(self.c.cookies)
        for url in ('/settings/sign-out-everywhere/', '/settings/download/', '/settings/delete/',
                    '/settings/email/'):
            self.assertEqual(c.post(url, {}).status_code, 403, url)


class SignOutEverywhereTests(Base):
    def test_other_device_is_signed_out_and_this_one_too(self):
        other = login(self.me)
        self.assertEqual(other.get('/dashboard/').status_code, 200)
        r = self.c.post('/settings/sign-out-everywhere/')
        self.assertRedirects(r, '/login/', fetch_redirect_response=False)
        self.assertEqual(self.c.get('/dashboard/').status_code, 302)
        self.assertEqual(other.get('/dashboard/').status_code, 302)

    def test_epoch_goes_up_and_signing_in_again_works(self):
        self.c.post('/settings/sign-out-everywhere/')
        self.assertEqual(one('SELECT session_epoch FROM users WHERE userid = %s', self.me['userid'])['session_epoch'], 1)
        self.assertEqual(login(self.me).get('/dashboard/').status_code, 200)

    def test_other_people_stay_signed_in(self):
        pal = login(self.pal)
        self.c.post('/settings/sign-out-everywhere/')
        self.assertEqual(pal.get('/dashboard/').status_code, 200)

    def test_epoch_zero_keeps_the_plain_password_fingerprint(self):
        plain = one('SELECT LEFT(md5(password), 12) AS f FROM users WHERE userid = %s', self.me['userid'])['f']
        self.assertEqual(get_session_user(self.me['userid'])['pw_fp'], plain)

    def test_fingerprint_changes_with_the_epoch(self):
        before = get_session_user(self.me['userid'])['pw_fp']
        execute('UPDATE users SET session_epoch = 1 WHERE userid = %s', self.me['userid'])
        after = get_session_user(self.me['userid'])['pw_fp']
        execute('UPDATE users SET session_epoch = 2 WHERE userid = %s', self.me['userid'])
        self.assertEqual(len({before, after, get_session_user(self.me['userid'])['pw_fp']}), 3)

    def test_password_change_still_signs_others_out_after_an_epoch_bump(self):
        self.c.post('/settings/sign-out-everywhere/')
        a, b = login(self.me), login(self.me)
        r = a.post('/change-password/', {'current_password': PASSWORD, 'password': 'NewPassw0rd!y',
                                         'password2': 'NewPassw0rd!y'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(a.get('/dashboard/').status_code, 200)
        self.assertEqual(b.get('/dashboard/').status_code, 302)

    def test_session_query_does_not_open_a_second_connection(self):
        with CountConnections() as counter:
            self.c.get('/dashboard/')
        self.assertEqual(len(counter.opened), 1)


class ChangeEmailTests(Base):
    def test_form_page_renders(self):
        r = self.c.get('/settings/email/')
        self.assertContains(r, 'mina@example.com')

    def test_wrong_password_sends_nothing(self):
        r = self.request_change(password='Wrong-pass1')
        self.assertContains(r, 'not correct')
        self.assertEqual(len(mail.outbox), 0)
        self.assertIsNone(email_change.get_pending(self.me['userid']))

    def test_same_address_is_refused(self):
        self.assertEqual(self.request_change(new='MINA@example.com').status_code, 200)
        self.assertEqual(len(mail.outbox), 0)

    def test_taken_address_is_refused(self):
        r = self.request_change(new='pal@example.com')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(mail.outbox), 0)

    def test_bad_address_is_refused(self):
        self.assertEqual(self.request_change(new='nonsense').status_code, 200)
        self.assertEqual(len(mail.outbox), 0)

    def test_code_goes_to_the_new_address_and_a_notice_to_the_old_one(self):
        r = self.request_change()
        self.assertRedirects(r, '/settings/email/verify/', fetch_redirect_response=False)
        to_new = [m for m in mail.outbox if m.to == ['mina.new@example.com']]
        to_old = [m for m in mail.outbox if m.to == ['mina@example.com']]
        self.assertEqual((len(to_new), len(to_old)), (1, 1))
        self.assertRegex(to_new[0].body, r'\b\d{6}\b')
        self.assertNotRegex(to_old[0].body, r'\b\d{6}\b')
        self.assertIn('m***@example.com', to_old[0].body)
        self.assertNotIn('mina.new', to_old[0].body)

    def test_old_address_stays_until_the_code_is_accepted(self):
        self.request_change()
        self.assertEqual(self.email_of(self.me), 'mina@example.com')

    def test_code_is_stored_only_as_a_hash(self):
        self.request_change()
        code = code_from([m for m in mail.outbox if m.to == ['mina.new@example.com']][0])
        row = one('SELECT * FROM email_change WHERE userid = %s', self.me['userid'])
        self.assertNotIn(code, ' '.join(str(v) for v in row.values()))

    def test_right_code_switches_the_address_and_confirms_to_the_old_one(self):
        self.request_change()
        code = code_from(mail.outbox[0] if mail.outbox[0].to == ['mina.new@example.com'] else mail.outbox[1])
        mail.outbox.clear()
        r = self.c.post('/settings/email/verify/', {'code': code})
        self.assertRedirects(r, '/settings/', fetch_redirect_response=False)
        self.assertEqual(self.email_of(self.me), 'mina.new@example.com')
        self.assertIsNone(email_change.get_pending(self.me['userid']))
        self.assertEqual([m.to for m in mail.outbox], [['mina@example.com']])

    def test_code_cannot_be_replayed(self):
        self.request_change()
        code = code_from([m for m in mail.outbox if m.to == ['mina.new@example.com']][0])
        self.c.post('/settings/email/verify/', {'code': code})
        r = self.c.post('/settings/email/verify/', {'code': code})
        self.assertRedirects(r, '/settings/email/', fetch_redirect_response=False)

    def test_wrong_code_is_refused_and_nothing_changes(self):
        self.request_change()
        r = self.c.post('/settings/email/verify/', {'code': '000000'})
        self.assertContains(r, 'not correct')
        self.assertEqual(self.email_of(self.me), 'mina@example.com')

    def test_too_many_wrong_codes_cancel_the_change(self):
        self.request_change()
        real = code_from([m for m in mail.outbox if m.to == ['mina.new@example.com']][0])
        guess = '111111' if real != '111111' else '222222'
        last = None
        for _ in range(5):
            last = self.c.post('/settings/email/verify/', {'code': guess})
        self.assertRedirects(last, '/settings/email/', fetch_redirect_response=False)
        self.assertIsNone(email_change.get_pending(self.me['userid']))
        self.assertEqual(self.email_of(self.me), 'mina@example.com')

    def test_expired_code_is_refused(self):
        self.request_change()
        code = code_from([m for m in mail.outbox if m.to == ['mina.new@example.com']][0])
        execute("UPDATE email_change SET expires_at = NOW() - INTERVAL '1 minute' WHERE userid = %s", self.me['userid'])
        r = self.c.post('/settings/email/verify/', {'code': code})
        self.assertContains(r, 'expired')
        self.assertEqual(self.email_of(self.me), 'mina@example.com')

    def test_code_for_another_person_does_not_work(self):
        self.request_change()
        code = code_from([m for m in mail.outbox if m.to == ['mina.new@example.com']][0])
        pal = login(self.pal)
        self.assertRedirects(pal.post('/settings/email/verify/', {'code': code}), '/settings/email/',
                             fetch_redirect_response=False)
        self.assertEqual(self.email_of(self.pal), 'pal@example.com')

    def test_address_taken_in_the_meantime(self):
        self.request_change()
        code = code_from([m for m in mail.outbox if m.to == ['mina.new@example.com']][0])
        execute("UPDATE users SET email = 'mina.new@example.com' WHERE userid = %s", self.pal['userid'])
        r = self.c.post('/settings/email/verify/', {'code': code})
        self.assertRedirects(r, '/settings/email/', fetch_redirect_response=False)
        self.assertEqual(self.email_of(self.me), 'mina@example.com')
        self.assertIsNone(email_change.get_pending(self.me['userid']))

    def test_resend_waits_for_the_cooldown_then_sends_a_new_code(self):
        self.request_change()
        mail.outbox.clear()
        self.c.post('/settings/email/resend/')
        self.assertEqual(len(mail.outbox), 0)
        execute("UPDATE email_change SET sent_at = NOW() - INTERVAL '1 hour' WHERE userid = %s", self.me['userid'])
        self.c.post('/settings/email/resend/')
        self.assertEqual([m.to for m in mail.outbox], [['mina.new@example.com']])

    def test_old_code_stops_working_after_a_resend(self):
        self.request_change()
        old = code_from([m for m in mail.outbox if m.to == ['mina.new@example.com']][0])
        execute("UPDATE email_change SET sent_at = NOW() - INTERVAL '1 hour' WHERE userid = %s", self.me['userid'])
        mail.outbox.clear()
        self.c.post('/settings/email/resend/')
        new = code_from(mail.outbox[0])
        if new != old:
            self.assertContains(self.c.post('/settings/email/verify/', {'code': old}), 'not correct')
        self.assertRedirects(self.c.post('/settings/email/verify/', {'code': new}), '/settings/',
                             fetch_redirect_response=False)

    def test_cancel_removes_the_request(self):
        self.request_change()
        self.c.post('/settings/email/cancel/')
        self.assertIsNone(email_change.get_pending(self.me['userid']))
        self.assertEqual(self.email_of(self.me), 'mina@example.com')

    def test_verify_without_a_request_goes_back_to_the_form(self):
        self.assertRedirects(self.c.get('/settings/email/verify/'), '/settings/email/', fetch_redirect_response=False)

    def test_new_request_replaces_the_old_one(self):
        self.request_change('first@example.com')
        self.request_change('second@example.com')
        self.assertEqual(email_change.get_pending(self.me['userid'])['new_email'], 'second@example.com')
        self.assertEqual(q('SELECT COUNT(*) AS n FROM email_change')[0]['n'], 1)

    def test_wrong_passwords_lock_the_form(self):
        for _ in range(settings.LOGIN_MAX_ATTEMPTS + 1):
            r = self.request_change(password='Wrong-pass1')
        self.assertEqual(len(mail.outbox), 0)
        reset_rate_limits_ok = self.request_change()
        self.assertEqual(reset_rate_limits_ok.status_code, 200, 'still locked with the right password')
        self.assertEqual(len(mail.outbox), 0)

    def test_mail_failure_is_reported_and_nothing_is_saved(self):
        with mock.patch('apps.core.email_service.send_mail', side_effect=Exception('smtp down')):
            r = self.request_change()
        self.assertContains(r, 'could not send')
        self.assertIsNone(email_change.get_pending(self.me['userid']))

    def test_notice_failure_does_not_break_the_change(self):
        real = mail.outbox
        with mock.patch('apps.core.email_service.EmailService.send_email_change_requested',
                        side_effect=Exception('x')):
            r = self.request_change()
        self.assertRedirects(r, '/settings/email/verify/', fetch_redirect_response=False)

    def test_mask_email(self):
        self.assertEqual(email_change.mask_email('ria.k@example.com'), 'r***@example.com')

    def test_one_connection_for_the_form(self):
        with CountConnections() as counter:
            self.c.get('/settings/email/')
        self.assertEqual(len(counter.opened), 1)


class DownloadTests(Base):
    def setUp(self):
        super().setUp()
        befriend(self.me, self.pal)
        self.gid = make_group('Walkers', creator=self.me, members=[self.pal])
        self.post = make_post(self.gid, self.me, 'hello walkers')
        make_comment(self.post, self.pal, 'hi back')
        make_event(self.gid, self.me, 'Evening walk')
        make_mail(self.pal, self.me, 'Secret subject', 'secret body')
        execute("UPDATE users SET bio = 'my bio' WHERE userid = %s", self.me['userid'])

    def download(self, client=None):
        return (client or self.c).post('/settings/download/')

    def test_it_is_a_json_attachment(self):
        r = self.download()
        self.assertEqual(r.status_code, 200)
        self.assertIn('attachment', r['Content-Disposition'])
        self.assertIn('cityconnect-data-mina.json', r['Content-Disposition'])
        self.assertIn('no-store', r['Cache-Control'])
        self.assertIsInstance(json.loads(r.content), dict)

    def test_it_holds_the_persons_own_things(self):
        text = self.download().content.decode()
        for needle in ('mina@example.com', 'hello walkers', 'Evening walk', 'Secret subject', 'secret body',
                       'my bio', 'Walkers', 'pal'):
            self.assertIn(needle, text, needle)

    def test_no_password_hash_no_other_emails_no_photo(self):
        stored = one('SELECT password FROM users WHERE userid = %s', self.me['userid'])['password']
        text = self.download().content.decode()
        self.assertNotIn(stored, text)
        self.assertNotIn('pal@example.com', text)
        for banned in ('"password"', 'avatar', 'session_epoch'):
            self.assertNotIn(banned, text, banned)

    def test_someone_elses_data_is_not_included(self):
        make_post(self.gid, self.pal, 'pals private musings')
        outsider = make_user('outsider')
        make_mail(outsider, self.pal, 'unrelated', 'unrelated body')
        text = self.download().content.decode()
        self.assertNotIn('unrelated body', text)
        self.assertNotIn('outsider', text)

    def test_rate_limit(self):
        for _ in range(DATA_EXPORT_RATE_MAX):
            self.assertEqual(self.download().status_code, 200)
        r = self.download()
        self.assertEqual(r.status_code, 302)
        self.assertNotIn('attachment', r.get('Content-Disposition', ''))

    def test_rate_limit_is_per_person(self):
        for _ in range(DATA_EXPORT_RATE_MAX + 1):
            self.download()
        self.assertEqual(self.download(login(self.pal)).status_code, 200)

    def test_one_connection(self):
        with CountConnections() as counter:
            self.download()
        self.assertEqual(len(counter.opened), 1)


class DeleteAccountTests(Base):
    def delete(self, client=None, username='mina', password=PASSWORD):
        return (client or self.c).post('/settings/delete/', {'username': username, 'password': password})

    def test_page_lists_what_goes_and_what_stays(self):
        gid = make_group('Mine', creator=self.me, members=[self.pal])
        make_post(gid, self.me)
        make_mail(self.me, self.pal)
        html = self.c.get('/settings/delete/').content.decode()
        self.assertIn('What goes', html)
        self.assertIn('What stays', html)
        self.assertIn('1 group(s) you created', html)

    def test_page_is_read_only(self):
        self.c.get('/settings/delete/')
        self.assertTrue(exists(self.me))

    def test_needs_the_username(self):
        r = self.delete(username='someone')
        self.assertContains(r, 'not your username')
        self.assertTrue(exists(self.me))

    def test_username_is_case_insensitive(self):
        self.delete(username='MINA')
        self.assertFalse(exists(self.me))

    def test_wrong_password_deletes_nothing(self):
        r = self.delete(password='Wrong-pass1')
        self.assertContains(r, 'not correct')
        self.assertTrue(exists(self.me))

    def test_wrong_passwords_lock_the_form(self):
        for _ in range(settings.LOGIN_MAX_ATTEMPTS + 1):
            self.delete(password='Wrong-pass1')
        self.delete()
        self.assertTrue(exists(self.me), 'locked even with the right password')

    def test_deleting_ends_the_session_and_says_goodbye(self):
        r = self.delete()
        self.assertEqual(r.status_code, 302)
        self.assertFalse(exists(self.me))
        self.assertEqual(self.c.get('/dashboard/').status_code, 302)
        self.assertEqual([m.to for m in mail.outbox], [['mina@example.com']])
        self.assertEqual(Client().post('/login/', {'username': 'mina', 'password': PASSWORD}).status_code, 200)

    def test_goodbye_failure_does_not_stop_the_deletion(self):
        with mock.patch('apps.core.email_service.send_mail', side_effect=Exception('smtp down')):
            self.delete()
        self.assertFalse(exists(self.me))

    def test_mail_is_removed_for_both_sides(self):
        make_mail(self.me, self.pal)
        make_mail(self.pal, self.me)
        make_mail(self.pal, make_user('third'))
        self.delete()
        self.assertEqual(q('SELECT COUNT(*) AS n FROM mail')[0]['n'], 1)

    def test_posts_comments_friends_ratings_and_blocks_go(self):
        gid = make_group('G', creator=self.pal, members=[self.me])
        post = make_post(gid, self.me)
        make_comment(post, self.pal)
        pal_post = make_post(gid, self.pal)
        make_comment(pal_post, self.me)
        befriend(self.me, self.pal)
        execute('INSERT INTO user_rating (rater_id, ratee_id, rating) VALUES (%s, %s, 5)', self.me['userid'],
                self.pal['userid'])
        execute('INSERT INTO user_block (blocker_id, blocked_id) VALUES (%s, %s)', self.pal['userid'], self.me['userid'])
        self.delete()
        self.assertEqual(q('SELECT COUNT(*) AS n FROM grouppost WHERE userid = %s', self.me['userid'])[0]['n'], 0)
        self.assertEqual(q('SELECT COUNT(*) AS n FROM groupcomment')[0]['n'], 0, 'comments on the deleted post go too')
        self.assertEqual(q('SELECT COUNT(*) AS n FROM friendship')[0]['n'], 0)
        self.assertEqual(q('SELECT COUNT(*) AS n FROM user_rating')[0]['n'], 0)
        self.assertEqual(q('SELECT COUNT(*) AS n FROM user_block')[0]['n'], 0)
        self.assertEqual(q('SELECT COUNT(*) AS n FROM grouppost')[0]['n'], 1, "pal's own post stays")

    def test_other_people_are_untouched(self):
        self.delete()
        self.assertTrue(exists(self.pal))

    def test_groups_they_created_stay_with_no_creator(self):
        gid = make_group('Stays', creator=self.me, members=[self.pal])
        self.delete()
        row = one('SELECT created_by FROM grouptable WHERE group_id = %s', gid)
        self.assertIsNotNone(row)
        self.assertIsNone(row['created_by'])
        html = login(self.pal).get(f'/groups/{gid}/').content.decode()
        self.assertIn('created by a deleted account', html)

    def test_upcoming_events_tell_their_attendees(self):
        gid = make_group('G', creator=self.me, members=[self.pal])
        make_event(gid, self.me, 'Upcoming one', days=3, going=[self.pal])
        make_event(gid, self.me, 'Old one', days=-3, going=[self.pal])
        self.delete()
        # pal also becomes the group's admin, which has its own notification
        notes = q("SELECT message, notif_type FROM notification WHERE recipient_id = %s AND notif_type <> 'group_admin'",
                  self.pal['userid'])
        self.assertEqual([n['notif_type'] for n in notes], ['event_cancelled'])
        self.assertIn('Upcoming one', notes[0]['message'])
        self.assertEqual(q('SELECT COUNT(*) AS n FROM event')[0]['n'], 0)

    def test_the_organiser_is_not_told_about_their_own_event(self):
        gid = make_group('G', creator=self.me, members=[self.pal])
        make_event(gid, self.me, 'Mine', going=[self.pal])
        self.delete()
        notes = q("SELECT recipient_id FROM notification WHERE notif_type = 'event_cancelled'")
        self.assertEqual([n['recipient_id'] for n in notes], [self.pal['userid']])

    def test_events_they_only_joined_stay(self):
        gid = make_group('G', creator=self.pal, members=[self.me])
        eid = make_event(gid, self.pal, going=[self.me])
        self.delete()
        self.assertIsNotNone(one('SELECT 1 AS x FROM event WHERE event_id = %s', eid))
        self.assertEqual(q('SELECT COUNT(*) AS n FROM notification')[0]['n'], 0)

    def test_reports_and_admin_log_survive(self):
        execute("""INSERT INTO report (reporter_id, reporter_name, target_type, target_id, reason)
                   VALUES (%s, 'mina', 'user', %s, 'spam')""", self.me['userid'], self.pal['userid'])
        execute("INSERT INTO admin_log (admin_id, admin_name, action, target_type) VALUES (%s, 'mina', 'x', 'user')",
                self.me['userid'])
        self.delete()
        row = one('SELECT reporter_id, reporter_name FROM report')
        self.assertEqual((row['reporter_id'], row['reporter_name']), (None, 'mina'))
        self.assertEqual(one('SELECT admin_id FROM admin_log')['admin_id'], None)

    def test_waiting_email_change_goes_with_the_account(self):
        self.request = self.c.post('/settings/email/', {'new_email': 'x@example.com', 'password': PASSWORD})
        self.delete()
        self.assertEqual(q('SELECT COUNT(*) AS n FROM email_change')[0]['n'], 0)

    def test_last_admin_cannot_delete_themselves(self):
        boss = make_user('boss', is_admin=True)
        r = self.delete(login(boss), username='boss')
        self.assertContains(r, 'only administrator')
        self.assertTrue(exists(boss))

    def test_an_admin_can_delete_when_another_admin_remains(self):
        boss, other = make_user('boss', is_admin=True), make_user('other', is_admin=True)
        self.delete(login(boss), username='boss')
        self.assertFalse(exists(boss))
        self.assertTrue(exists(other))

    def test_restricted_admin_does_not_count_as_a_second_admin(self):
        boss = make_user('boss', is_admin=True)
        make_user('locked', is_admin=True, is_restricted=True)
        self.delete(login(boss), username='boss')
        self.assertTrue(exists(boss))

    def test_deleted_name_can_be_registered_again(self):
        self.delete()
        self.assertTrue(make_user('mina'))

    def test_one_connection_for_the_page(self):
        with CountConnections() as counter:
            self.c.get('/settings/delete/')
        self.assertEqual(len(counter.opened), 1)


class SchemaTests(DBTestCase):
    def test_email_change_is_a_known_table(self):
        self.assertIn('email_change', DB_TABLES)

    def test_schema_and_upgrade_know_the_new_things(self):
        for text in (SCHEMA, UPGRADE):
            self.assertIn('session_epoch', text)
            self.assertIn('email_change', text)
            self.assertIn("'event_cancelled'", text)

    def test_upgrade_is_idempotent(self):
        from apps.core.db import db_cursor
        apply_upgrades(UPGRADE, UPGRADE)

    def test_every_notification_type_is_in_the_check_and_the_factory(self):
        self.assertIn('event_cancelled', NOTIFICATION_TYPES)
        for kind in NOTIFICATION_TYPES:
            self.assertIn(f"'{kind}'", SCHEMA, kind)
            self.assertIn(kind, notification_factory.types)

    def test_event_cancelled_notification_text(self):
        user = make_user('x')
        from apps.notifications.services import notify
        self.assertTrue(notify('event_cancelled', user['userid'], event_name='Picnic'))
        row = one('SELECT message FROM notification WHERE recipient_id = %s', user['userid'])
        self.assertIn('Picnic', row['message'])