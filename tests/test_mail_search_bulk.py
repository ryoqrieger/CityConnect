"""Sprint 11: searching a mail folder, acting on several mails at once, and marking unread."""
from pathlib import Path

from apps.core.components import MAIL_BULK_MAX

from .base import apply_upgrades, execute, make_mail, one, q
from .test_mail import MailTestCase, ids, mail

UPGRADE = (Path(__file__).resolve().parent.parent / 'schema' / 'upgrade_sprint11.sql').read_text(encoding='utf-8')


class SearchTests(MailTestCase):
    def setUp(self):
        super().setUp()
        self.a = make_mail(self.pal, self.me, subject='Football on Friday', body='bring boots')
        self.b = make_mail(self.third, self.me, subject='Notes', body='the FOOTBALL ticket')
        self.c = make_mail(self.me, self.pal, subject='Lunch', body='rice')

    def found(self, folder, text, client=None):
        return sorted(ids(client or self.mc, f'/mail/{folder}/?q={text}'))

    def test_it_looks_at_subject_body_and_person_ignoring_case(self):
        self.assertEqual(self.found('inbox', 'football'), sorted([self.a, self.b]))
        self.assertEqual(self.found('inbox', 'BOOTS'), [self.a])
        self.assertEqual(self.found('inbox', 'third'), [self.b])
        self.assertEqual(self.found('sent', 'pal'), [self.c])
        self.assertEqual(self.found('sent', 'football'), [])

    def test_my_own_name_does_not_match_everything(self):
        self.assertEqual(self.found('inbox', 'me'), [])

    def test_the_bin_is_searchable(self):
        execute('UPDATE mail SET receiver_binned_at = NOW() WHERE mail_id = %s', self.a)
        self.assertEqual(self.found('bin', 'football'), [self.a])
        self.assertEqual(self.found('inbox', 'football'), [self.b])

    def test_search_never_reaches_other_peoples_mail(self):
        outsider = self.tc
        self.assertEqual(self.found('inbox', 'football', outsider), [])
        self.assertEqual(self.found('sent', 'football', outsider), [self.b])

    def test_wildcards_are_plain_text_and_odd_input_is_safe(self):
        for text in ('%25', '_', '%00', "'", 'x' * 500):
            response = self.mc.get(f'/mail/inbox/?q={text}')
            self.assertEqual(response.status_code, 200, text)
        self.assertEqual(self.found('inbox', '%25'), [])
        self.assertEqual(self.found('inbox', '_'), [])

    def test_pages_keep_the_search(self):
        for i in range(16):
            make_mail(self.pal, self.me, subject=f'match {i}')
        html = self.mc.get('/mail/inbox/?q=match').content.decode()
        self.assertIn('page=2&amp;q=match', html)
        self.assertEqual(len(ids(self.mc, '/mail/inbox/?q=match&page=2')), 1)

    def test_the_search_box_escapes_what_was_typed(self):
        html = self.mc.get('/mail/inbox/?q=<script>x').content.decode()
        self.assertNotIn('<script>x', html)
        self.assertIn('No mail here matches', html)


class BulkTests(MailTestCase):
    def setUp(self):
        super().setUp()
        self.one = make_mail(self.pal, self.me)
        self.two = make_mail(self.third, self.me)
        self.sent = make_mail(self.me, self.pal)
        self.theirs = make_mail(self.pal, self.third)

    def bulk(self, folder, action, mail_ids, **extra):
        return self.mc.post(f'/mail/bulk/{folder}/', {'action': action, 'ids': mail_ids, **extra}, follow=True)

    def test_delete_restore_and_delete_forever(self):
        response = self.bulk('inbox', 'delete', [self.one, self.two])
        self.assertIn('2 mails moved to the Bin', response.content.decode())
        self.assertEqual(sorted(ids(self.mc, '/mail/bin/')), sorted([self.one, self.two]))
        self.bulk('bin', 'restore', [self.one])
        self.assertIsNone(mail(self.one)['receiver_binned_at'])
        self.bulk('bin', 'purge', [self.one, self.two])
        self.assertTrue(mail(self.two)['receiver_purged'])
        self.assertFalse(mail(self.one)['receiver_purged'], 'only what is in the Bin')

    def test_other_peoples_mail_is_never_touched(self):
        for action in ('delete', 'unread', 'read'):
            self.bulk('inbox', action, [self.theirs])
        row = mail(self.theirs)
        self.assertEqual((row['receiver_binned_at'], row['sender_binned_at'], row['is_read']), (None, None, False))
        execute('UPDATE mail SET receiver_binned_at = NOW(), sender_binned_at = NOW() WHERE mail_id = %s', self.theirs)
        for action in ('restore', 'purge'):
            self.bulk('bin', action, [self.theirs])
        row = mail(self.theirs)
        self.assertIsNotNone(row['receiver_binned_at'])
        self.assertFalse(row['receiver_purged'] or row['sender_purged'])

    def test_read_and_unread_apply_only_to_received_mail(self):
        response = self.bulk('inbox', 'read', [self.one, self.sent])
        self.assertIn('1 mail marked as read', response.content.decode())
        self.assertTrue(mail(self.one)['is_read'])
        self.assertFalse(mail(self.sent)['is_read'])
        self.bulk('inbox', 'unread', [self.one])
        self.assertFalse(mail(self.one)['is_read'])

    def test_bad_requests_change_nothing(self):
        for folder, action, chosen in (('inbox', 'purge', [self.one]), ('sent', 'unread', [self.sent]),
                                       ('inbox', 'explode', [self.one]), ('inbox', 'delete', []),
                                       ('inbox', 'delete', ['abc', '-1', '9' * 30, '²'])):
            self.assertEqual(self.bulk(folder, action, chosen).status_code, 200)
        self.assertEqual(q('SELECT COUNT(*) AS n FROM mail WHERE receiver_binned_at IS NOT NULL '
                           'OR sender_binned_at IS NOT NULL')[0]['n'], 0)
        self.assertEqual(self.mc.post('/mail/bulk/nope/').status_code, 404)
        self.assertEqual(self.mc.get('/mail/bulk/inbox/').status_code, 405)

    def test_one_request_touches_a_limited_number(self):
        self.bulk('inbox', 'delete', list(range(100000, 100000 + MAIL_BULK_MAX)) + [self.one])
        self.assertIsNone(mail(self.one)['receiver_binned_at'])

    def test_it_returns_only_to_a_safe_place(self):
        back = '/mail/inbox/?page=1&q=Hello'
        self.assertEqual(self.bulk('inbox', 'read', [self.one], next=back).redirect_chain[-1][0], back)
        response = self.mc.post('/mail/bulk/inbox/', {'action': 'read', 'ids': [self.two],
                                                      'next': 'https://evil.example/'})
        self.assertEqual(response['Location'], '/mail/inbox/')

    def test_the_tick_boxes_belong_to_the_bulk_form(self):
        html = self.mc.get('/mail/inbox/').content.decode()
        self.assertIn('id="mail-bulk"', html)
        self.assertEqual(html.count('form="mail-bulk"'), 2)
        self.assertIn('data-check-all="ids"', html)
        self.assertNotIn('value="purge"', html)


class MarkUnreadTests(MailTestCase):
    def test_from_an_open_mail_back_to_the_inbox(self):
        m = make_mail(self.pal, self.me)
        self.assertIn('Mark as unread', self.mc.get(f'/mail/{m}/').content.decode())
        response = self.mc.post(f'/mail/{m}/unread/')
        self.assertEqual(response['Location'], '/mail/inbox/')
        self.assertFalse(mail(m)['is_read'])

    def test_the_sender_still_sees_read(self):
        m = make_mail(self.me, self.pal)
        self.pc.get(f'/mail/{m}/')
        self.pc.post(f'/mail/{m}/unread/')
        html = self.mc.get('/mail/sent/').content.decode()
        self.assertIn('badge-success">Read<', html)

    def test_only_the_receiver_can(self):
        m = make_mail(self.me, self.pal, is_read=True)
        self.assertNotIn('Mark as unread', self.mc.get(f'/mail/{m}/').content.decode())
        for client in (self.mc, self.tc):
            client.post(f'/mail/{m}/unread/')
        self.assertTrue(mail(m)['is_read'])
        self.assertEqual(self.pc.get(f'/mail/{m}/unread/').status_code, 405)

    def test_the_upgrade_adds_the_column_and_can_run_twice(self):
        execute('ALTER TABLE mail DROP COLUMN was_read')
        apply_upgrades(UPGRADE)
        m = make_mail(self.pal, self.me)
        self.assertFalse(one('SELECT was_read FROM mail WHERE mail_id = %s', m)['was_read'])