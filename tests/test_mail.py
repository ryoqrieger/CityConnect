"""Mail: friends-only email-style messages with Inbox, Sent and Bin."""
import re

from unittest import mock
from django.core.cache import cache
from django.test import Client

from tests.base import DBTestCase, befriend, login, make_mail, make_user, one, q

IDS = re.compile(r'href="/mail/(\d+)/"')


def ids(client, url):
    return [int(i) for i in IDS.findall(client.get(url).content.decode())]


def mail(mail_id):
    return one('SELECT * FROM mail WHERE mail_id = %s', mail_id)


class MailTestCase(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me, self.pal, self.third = make_user('me'), make_user('pal'), make_user('third')
        befriend(self.me, self.pal)
        befriend(self.me, self.third)
        self.mc, self.pc, self.tc = login(self.me), login(self.pal), login(self.third)


class AccessTests(MailTestCase):
    def test_everything_needs_login_and_actions_need_post(self):
        m = make_mail(self.pal, self.me)
        for url in ('/mail/', '/mail/inbox/', '/mail/sent/', '/mail/bin/', '/mail/compose/', f'/mail/{m}/'):
            self.assertEqual(Client().get(url).status_code, 302, url)
        for url in (f'/mail/{m}/delete/', f'/mail/{m}/restore/', f'/mail/{m}/purge/', '/mail/bin/empty/'):
            self.assertEqual(self.mc.get(url).status_code, 405, url)
            self.assertEqual(Client().post(url).status_code, 302, url)

    def test_mail_home_is_the_inbox(self):
        self.assertTrue(self.mc.get('/mail/')['Location'].endswith('/mail/inbox/'))

    def test_a_third_person_cannot_read_reply_to_or_bin_someone_elses_mail(self):
        m = make_mail(self.pal, self.me)
        self.assertEqual(self.tc.get(f'/mail/{m}/').status_code, 404)
        self.assertEqual(self.tc.get(f'/mail/compose/?reply={m}').status_code, 404)
        self.tc.post(f'/mail/{m}/delete/')
        self.tc.post(f'/mail/{m}/restore/')
        self.tc.post(f'/mail/{m}/purge/')
        row = mail(m)
        self.assertIsNone(row['receiver_binned_at'])
        self.assertIsNone(row['sender_binned_at'])
        self.assertFalse(row['receiver_purged'])
        self.assertEqual(self.mc.get('/mail/99999999/').status_code, 404)


class FoldersTests(MailTestCase):
    def test_inbox_and_sent_are_newest_first_and_paged_at_fifteen(self):
        received = [make_mail(self.pal, self.me, f'in {i}') for i in range(17)]
        sent = [make_mail(self.me, self.pal, f'out {i}') for i in range(3)]
        self.assertEqual(ids(self.mc, '/mail/inbox/'), received[::-1][:15])
        self.assertEqual(ids(self.mc, '/mail/inbox/?page=2'), received[::-1][15:])
        self.assertEqual(ids(self.mc, '/mail/sent/'), sent[::-1])
        self.assertEqual(self.mc.get('/mail/inbox/?page=99').status_code, 200)

    def test_unread_badge_counts_only_unread_unbinned_mail(self):
        make_mail(self.pal, self.me, is_read=True)
        make_mail(self.pal, self.me)
        binned = make_mail(self.pal, self.me)
        make_mail(self.third, self.me)
        self.mc.post(f'/mail/{binned}/delete/')
        html = self.mc.get('/mail/inbox/').content.decode()
        self.assertIn('nav-badge">2<', html)
        self.assertIn('mail-unread', html)

    def test_other_peoples_mail_never_appears(self):
        make_mail(self.pal, self.third, 'private talk')
        self.assertEqual(ids(self.mc, '/mail/inbox/') + ids(self.mc, '/mail/sent/'), [])


class ComposeTests(MailTestCase):
    def send(self, **over):
        data = {'to': 'pal', 'subject': 'Hi <b>there</b>', 'body': 'Line1\nLine2 <script>alert(1)</script>'}
        data.update(over)
        return self.mc.post('/mail/compose/', data)

    def test_compose_page_prefills_and_suggests_friends(self):
        html = self.mc.get('/mail/compose/?to=pal').content.decode()
        self.assertIn('value="pal"', html)
        self.assertIn('<option value="pal">', html)
        self.assertNotIn('<option value="me">', html)

    def test_send_stores_the_mail_and_shows_it_escaped(self):
        r = self.send()
        self.assertEqual((r.status_code, r['Location'].endswith('/mail/sent/')), (302, True))
        row = one('SELECT * FROM mail')
        self.assertEqual((row['sender_id'], row['receiver_id'], row['subject'], row['is_read']),
                         (self.me['userid'], self.pal['userid'], 'Hi <b>there</b>', False))
        sent = self.mc.get('/mail/sent/').content.decode()
        self.assertIn('Hi &lt;b&gt;there&lt;/b&gt;', sent)
        self.assertNotIn('Hi <b>there</b>', sent)
        body = self.pc.get(f'/mail/{row["mail_id"]}/').content.decode()
        self.assertIn('&lt;script&gt;', body)
        self.assertNotIn('<script>alert', body)

    def test_only_friends_can_get_mail(self):
        stranger = make_user('stranger')
        self.send(to='stranger')
        self.assertEqual(one('SELECT COUNT(*) AS n FROM mail')['n'], 0)

    def test_restricted_friends_and_yourself_are_refused(self):
        bad = make_user('shanto', is_restricted=True)
        befriend(self.me, bad)
        self.send(to='shanto')
        self.send(to='me')
        self.send(to='nobody')
        self.assertEqual(one('SELECT COUNT(*) AS n FROM mail')['n'], 0)

    def test_recipient_name_is_not_case_sensitive(self):
        self.send(to='PAL')
        self.assertEqual(one('SELECT COUNT(*) AS n FROM mail')['n'], 1)

    def test_invalid_mail_is_refused(self):
        for over in ({'subject': '   '}, {'body': '  '}, {'subject': 's' * 151}, {'body': 'b' * 5001}, {'to': ''}):
            self.assertEqual(self.send(**over).status_code, 200, over)
        self.assertEqual(one('SELECT COUNT(*) AS n FROM mail')['n'], 0)

    @mock.patch('apps.mail.services.MAIL_RATE_WINDOW', 10 ** 7)  # a window that cannot roll over mid-test, even on a slow computer
    def test_sending_is_limited_to_ten_a_minute(self):
        cache.clear()
        for i in range(13):
            self.send(subject=f'spam {i}')
        self.assertEqual(one('SELECT COUNT(*) AS n FROM mail')['n'], 10)

    def test_receiver_gets_a_notification(self):
        self.send()
        self.assertIsNotNone(one("SELECT 1 AS x FROM notification WHERE notif_type = 'new_mail' AND recipient_id = %s",
                                 self.pal['userid']))

    def test_a_failing_notification_does_not_block_sending(self):
        from unittest import mock
        with mock.patch('apps.notifications.repository.db_cursor', side_effect=RuntimeError('down')):
            self.send()
        self.assertEqual(one('SELECT COUNT(*) AS n FROM mail')['n'], 1)

    def test_csrf_is_enforced(self):
        c = Client(enforce_csrf_checks=True)
        c.cookies.update(self.mc.cookies)
        self.assertEqual(c.post('/mail/compose/', {'to': 'pal', 'subject': 's', 'body': 'b'}).status_code, 403)


class ReadAndReplyTests(MailTestCase):
    def setUp(self):
        super().setUp()
        self.m = make_mail(self.pal, self.me, 'Hello', 'Line1\nLine2')

    def test_reading_marks_it_read_for_the_receiver_only(self):
        self.mc.get(f'/mail/{self.m}/')
        self.assertTrue(mail(self.m)['is_read'])
        other = make_mail(self.me, self.pal)
        self.mc.get(f'/mail/{other}/')
        self.assertFalse(mail(other)['is_read'], 'the sender opening a mail does not mark it read')
        self.assertIn('Unread', self.mc.get('/mail/sent/').content.decode())
        self.pc.get(f'/mail/{other}/')
        self.assertIn('Read', self.mc.get('/mail/sent/').content.decode())

    def test_line_breaks_are_kept_and_reply_button_is_for_the_receiver(self):
        html = self.mc.get(f'/mail/{self.m}/').content.decode()
        self.assertTrue('<br>' in html or '<p>' in html)
        self.assertIn(f'?reply={self.m}', html)
        self.assertNotIn('?reply=', self.pc.get(f'/mail/{self.m}/').content.decode())

    def test_reply_prefills_recipient_and_subject_once(self):
        html = self.mc.get(f'/mail/compose/?reply={self.m}').content.decode()
        self.assertIn('value="pal"', html)
        self.assertIn('value="Re: Hello"', html)
        re_mail = make_mail(self.pal, self.me, 'Re: Hello')
        self.assertIn('value="Re: Hello"', self.mc.get(f'/mail/compose/?reply={re_mail}').content.decode())
        self.assertEqual(self.pc.get(f'/mail/compose/?reply={self.m}').status_code, 404, 'cannot reply to your own mail')


class BinTests(MailTestCase):
    def setUp(self):
        super().setUp()
        self.got = make_mail(self.pal, self.me, 'got')
        self.sent = make_mail(self.me, self.pal, 'sent')

    def test_delete_moves_only_my_copy_to_the_bin(self):
        r = self.mc.post(f'/mail/{self.got}/delete/', {'next': '/mail/inbox/'})
        self.assertEqual(r['Location'], '/mail/inbox/')
        row = mail(self.got)
        self.assertIsNotNone(row['receiver_binned_at'])
        self.assertIsNone(row['sender_binned_at'])
        self.assertNotIn(self.got, ids(self.mc, '/mail/inbox/'))
        self.assertIn(self.got, ids(self.pc, '/mail/sent/'))
        self.mc.post(f'/mail/{self.sent}/delete/')
        self.assertIsNotNone(mail(self.sent)['sender_binned_at'])
        html = self.mc.get('/mail/bin/').content.decode()
        self.assertEqual([int(i) for i in IDS.findall(html)], [self.sent, self.got], 'newest binned first')
        self.assertIn('Received', html)
        self.assertIn('Sent', html)

    def test_binned_mail_can_be_read_but_only_restored_or_purged(self):
        self.mc.post(f'/mail/{self.got}/delete/')
        html = self.mc.get(f'/mail/{self.got}/').content.decode()
        self.assertIn('in your Bin', html)
        self.assertIn(f'/mail/{self.got}/restore/', html)
        self.assertNotIn(f'/mail/{self.got}/delete/', html)

    def test_restore_puts_it_back(self):
        self.mc.post(f'/mail/{self.got}/delete/')
        self.mc.post(f'/mail/{self.got}/restore/')
        self.assertIsNone(mail(self.got)['receiver_binned_at'])
        self.assertIn(self.got, ids(self.mc, '/mail/inbox/'))
        self.mc.post(f'/mail/{self.got}/restore/')

    def test_purge_works_only_from_the_bin_and_only_for_me(self):
        self.mc.post(f'/mail/{self.got}/purge/')
        self.assertFalse(mail(self.got)['receiver_purged'], 'must be in the Bin first')
        self.mc.post(f'/mail/{self.got}/delete/')
        self.mc.post(f'/mail/{self.got}/purge/')
        row = mail(self.got)
        self.assertTrue(row['receiver_purged'])
        self.assertFalse(row['sender_purged'])
        self.assertEqual(self.mc.get(f'/mail/{self.got}/').status_code, 404)
        self.assertEqual(self.pc.get(f'/mail/{self.got}/').status_code, 200)

    def test_the_row_disappears_once_both_people_purged(self):
        self.mc.post(f'/mail/{self.got}/delete/')
        self.mc.post(f'/mail/{self.got}/purge/')
        self.pc.post(f'/mail/{self.got}/delete/')
        self.pc.post(f'/mail/{self.got}/purge/')
        self.assertIsNone(mail(self.got))

    def test_empty_bin_removes_only_my_binned_mail(self):
        keep = make_mail(self.pal, self.me, 'keep')
        self.mc.post(f'/mail/{self.got}/delete/')
        self.mc.post(f'/mail/{self.sent}/delete/')
        self.mc.post('/mail/bin/empty/')
        self.assertEqual(ids(self.mc, '/mail/bin/'), [])
        self.assertIn(keep, ids(self.mc, '/mail/inbox/'))
        self.assertTrue(mail(self.got)['receiver_purged'])
        self.assertEqual(self.mc.post('/mail/bin/empty/').status_code, 302, 'empty bin twice is fine')

    def test_deleting_an_account_removes_its_mail(self):
        from tests.base import execute
        execute('DELETE FROM users WHERE userid = %s', self.pal['userid'])
        self.assertEqual(one('SELECT COUNT(*) AS n FROM mail')['n'], 0)