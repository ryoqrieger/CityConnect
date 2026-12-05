"""Notifications: the Factory pattern, the best-effort notify() helper, the hooks and the page."""
import re

from django.test import Client
from django.urls import reverse

from apps.core.components import NOTIFICATION_TYPES
from apps.notifications.factory import (Notification, NotificationCreator, UnknownNotificationType,
                                        notification_factory)
from apps.notifications.services import notify, notify_many
from tests.base import DBTestCase, befriend, execute, login, make_user, one, q


def notes(user_id):
    return q('SELECT * FROM notification WHERE recipient_id = %s ORDER BY notification_id', user_id)


class FactoryTests(DBTestCase):
    def test_each_creator_builds_its_own_message_and_link(self):
        f = notification_factory
        self.assertEqual(f.create('friend_request', 5, sender_name='ria'),
                         Notification(5, 'friend_request', 'ria sent you a friend request.', '/social/requests/'))
        n = f.create('request_accepted', 5, friend_name='ria', friend_id=1)
        self.assertEqual((n.message, n.url), ('ria accepted your friend request.', '/profile/1/'))
        n = f.create('new_mail', 5, sender_name='ria', subject='Hi', mail_id=9)
        self.assertEqual((n.message, n.url), ('New mail from ria: Hi', '/mail/9/'))
        n = f.create('content_removed', 5, kind='group', label='G')
        self.assertEqual(n.message, 'An administrator deleted your group "G".')
        n = f.create('content_removed', 5, kind='post', label='G', group_id=3, reason='Spam')
        self.assertEqual((n.message, n.url), ('An administrator removed your post in "G". Reason: Spam', '/groups/3/'))

    def test_long_subjects_are_shortened(self):
        n = notification_factory.create('new_mail', 5, sender_name='ria', subject='x' * 200, mail_id=9)
        self.assertLess(len(n.message), 100)
        self.assertTrue(n.message.endswith('…'))

    def test_unknown_types_and_missing_details_raise(self):
        with self.assertRaises(UnknownNotificationType):
            notification_factory.create('bogus', 1)
        with self.assertRaises(KeyError):
            notification_factory.create('friend_request', 1)
        with self.assertRaises(KeyError):
            notification_factory.create('content_removed', 1, kind='nope', label='x')

    def test_every_creator_matches_a_type_the_database_accepts(self):
        self.assertTrue(set(notification_factory.types) <= set(NOTIFICATION_TYPES))
        self.assertEqual(set(notification_factory.types), set(NOTIFICATION_TYPES))

    def test_the_factory_is_extended_by_registering_a_creator(self):
        class Custom(NotificationCreator):
            notif_type = 'event_created'

            def create(self, recipient_id, **details):
                return self._build(recipient_id, 'custom', '/c/')
        original = notification_factory._creators['event_created']
        try:
            notification_factory.register(Custom())
            self.assertEqual(notification_factory.create('event_created', 1).message, 'custom')
        finally:
            notification_factory.register(original)


class NotifyHelperTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me = make_user('me')

    def test_notify_stores_a_row(self):
        self.assertTrue(notify('friend_request', self.me['userid'], sender_name='zz'))
        self.assertEqual(notes(self.me['userid'])[0]['message'], 'zz sent you a friend request.')

    def test_notify_never_raises(self):
        self.assertFalse(notify('bogus', self.me['userid']))
        self.assertFalse(notify('friend_request', self.me['userid']))
        self.assertFalse(notify('friend_request', 999999, sender_name='a'))

    def test_notify_many_inserts_in_one_go_and_ignores_empty_lists(self):
        others = [make_user(f'u{i}') for i in range(3)]
        notify_many('content_removed', [u['userid'] for u in others], kind='group', label='G')
        self.assertEqual(one('SELECT COUNT(*) AS n FROM notification')['n'], 3)
        notify_many('content_removed', [], kind='group', label='G')
        self.assertEqual(one('SELECT COUNT(*) AS n FROM notification')['n'], 3)


class HookTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me, self.you = make_user('me'), make_user('you')
        self.mc, self.yc = login(self.me), login(self.you)

    def test_friend_request_notifies_the_receiver_once(self):
        send = reverse('social:send_request', args=[self.you['userid']])
        self.mc.post(send)
        self.mc.post(send)
        got = notes(self.you['userid'])
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]['notif_type'], got[0]['message'], got[0]['is_read']),
                         ('friend_request', 'me sent you a friend request.', False))
        self.mc.post(reverse('social:send_request', args=[self.me['userid']]))
        self.assertEqual(notes(self.me['userid']), [])

    def test_accepting_notifies_the_sender_once(self):
        self.mc.post(reverse('social:send_request', args=[self.you['userid']]))
        rid = one('SELECT request_id FROM friendrequest')['request_id']
        self.yc.post(reverse('social:accept_request', args=[rid]))
        self.yc.post(reverse('social:accept_request', args=[rid]))
        got = notes(self.me['userid'])
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]['message'], got[0]['url']), ('you accepted your friend request.', f'/profile/{self.you["userid"]}/'))

    def test_mail_notifies_the_receiver_but_a_failed_mail_does_not(self):
        befriend(self.me, self.you)
        self.mc.post('/mail/compose/', {'to': 'you', 'subject': 'Hello friend', 'body': 'hi'})
        mail_id = one('SELECT mail_id FROM mail')['mail_id']
        got = notes(self.you['userid'])
        self.assertEqual((got[0]['message'], got[0]['url']), ('New mail from me: Hello friend', f'/mail/{mail_id}/'))
        self.mc.post('/mail/compose/', {'to': 'you', 'subject': '', 'body': 'hi'})
        self.assertEqual(len(notes(self.you['userid'])), 1)


class NotificationPageTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.me, self.other = make_user('me'), make_user('other')
        self.client = login(self.me)
        for i in range(17):
            notify('friend_request', self.me['userid'], sender_name=f'p{i:02d}')
        notify('friend_request', self.other['userid'], sender_name='not-mine')

    def test_login_needed_and_actions_need_post(self):
        for url in ('/notifications/', '/notifications/read-all/', '/notifications/clear-read/'):
            self.assertEqual(Client().get(url).status_code, 302, url)
        self.assertEqual(self.client.get('/notifications/read-all/').status_code, 405)
        self.assertEqual(self.client.get('/notifications/clear-read/').status_code, 405)

    def test_only_my_notifications_are_listed_newest_first_and_paged(self):
        html = self.client.get('/notifications/').content.decode()
        self.assertNotIn('not-mine', html)
        self.assertEqual(len(re.findall(r'/notifications/\d+/open/', html)), 15)
        self.assertLess(html.index('p16'), html.index('p15'))
        self.assertEqual(len(re.findall(r'/notifications/\d+/open/', self.client.get('/notifications/?page=2').content.decode())), 2)
        self.assertEqual(self.client.get('/notifications/?page=abc').status_code, 200)

    def test_badge_counts_unread(self):
        self.assertIn('nav-badge">17<', self.client.get('/dashboard/').content.decode())

    def test_opening_marks_read_and_goes_to_the_link(self):
        nid = notes(self.me['userid'])[0]['notification_id']
        r = self.client.post(f'/notifications/{nid}/open/')
        self.assertEqual(r['Location'], '/social/requests/')
        self.assertTrue(one('SELECT is_read FROM notification WHERE notification_id = %s', nid)['is_read'])
        self.assertIn('nav-badge">16<', self.client.get('/dashboard/').content.decode())

    def test_nobody_can_open_or_delete_someone_elses_notification(self):
        theirs = notes(self.other['userid'])[0]['notification_id']
        self.client.post(f'/notifications/{theirs}/open/')
        self.client.post(f'/notifications/{theirs}/delete/')
        row = one('SELECT is_read FROM notification WHERE notification_id = %s', theirs)
        self.assertIsNotNone(row)
        self.assertFalse(row['is_read'])

    def test_read_all_and_clear_read_and_delete(self):
        first = notes(self.me['userid'])[0]['notification_id']
        self.client.post(f'/notifications/{first}/delete/')
        self.assertIsNone(one('SELECT 1 AS x FROM notification WHERE notification_id = %s', first))
        self.client.post('/notifications/read-all/')
        self.assertEqual(one('SELECT COUNT(*) AS n FROM notification WHERE recipient_id = %s AND NOT is_read',
                             self.me['userid'])['n'], 0)
        self.client.post('/notifications/clear-read/')
        self.assertEqual(notes(self.me['userid']), [])
        self.assertEqual(len(notes(self.other['userid'])), 1, 'other people keep theirs')

    def test_csrf_is_enforced(self):
        c = Client(enforce_csrf_checks=True)
        c.cookies.update(self.client.cookies)
        self.assertEqual(c.post('/notifications/read-all/').status_code, 403)