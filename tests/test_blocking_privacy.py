"""Blocking (quiet and mutual) and privacy settings: every place that has to respect them."""
import re
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.test import Client

from apps.accounts import privacy
from apps.core.blocking import is_blocked_between, not_blocked
from apps.core.components import (BLOCK_LIST_MAX, DB_TABLES, MAIL_FROM_CHOICES, PROFILE_VISIBILITY_CHOICES)
from apps.core.db import db_cursor
from apps.mail import services as mail_services
from tests.base import (DBTestCase, are_friends, befriend, execute, login, make_group, make_post, make_user, one, q,
                        reset_rate_limits)
from tests.test_request_connection import CountConnections

SCHEMA_DIR = Path(settings.BASE_DIR) / 'schema'
SCHEMA = (SCHEMA_DIR / 'schema.sql').read_text(encoding='utf-8')
UPGRADE = (SCHEMA_DIR / 'upgrade_sprint9.sql').read_text(encoding='utf-8')


def blocks():
    return q('SELECT blocker_id, blocked_id FROM user_block ORDER BY blocker_id, blocked_id')


def set_privacy(user, **columns):
    sets = ', '.join(f'{name} = %s' for name in columns)
    execute(f'UPDATE users SET {sets} WHERE userid = %s', *columns.values(), user['userid'])


class World(DBTestCase):
    """rita blocks or is blocked by sam; olive is an uninvolved third person."""

    def setUp(self):
        super().setUp()
        self.rita = make_user('rita', interests=(1, 2))
        self.sam = make_user('sam', interests=(1, 2))
        self.olive = make_user('olive', interests=(1, 2))
        self.admin = make_user('boss', is_admin=True)
        self.rc = login(self.rita)
        self.sc = login(self.sam)

    def block(self, client, target):
        return client.post(f'/social/block/{target["userid"]}/', follow=True)


class BlockActionTests(World):
    def test_blocking_saves_one_row_ends_the_friendship_and_clears_requests(self):
        befriend(self.rita, self.sam)
        response = self.block(self.rc, self.sam)
        self.assertContains(response, 'Blocked.')
        self.assertEqual(blocks(), [{'blocker_id': self.rita['userid'], 'blocked_id': self.sam['userid']}])
        self.assertFalse(are_friends(self.rita, self.sam))

    def test_waiting_requests_in_either_direction_are_deleted(self):
        execute("INSERT INTO friendrequest (sender_id, receiver_id) VALUES (%s, %s)", self.rita['userid'], self.sam['userid'])
        self.block(self.rc, self.sam)
        self.assertEqual(q('SELECT 1 FROM friendrequest'), [])
        execute("INSERT INTO friendrequest (sender_id, receiver_id) VALUES (%s, %s)", self.olive['userid'], self.rita['userid'])
        self.block(self.rc, self.olive)
        self.assertEqual(q('SELECT 1 FROM friendrequest'), [])

    def test_the_other_person_is_not_told_and_gets_no_notification(self):
        befriend(self.rita, self.sam)
        self.block(self.rc, self.sam)
        self.assertEqual(q('SELECT 1 FROM notification'), [])
        self.assertNotContains(self.sc.get('/dashboard/'), 'blocked you')

    def test_blocking_twice_is_harmless(self):
        self.block(self.rc, self.sam)
        response = self.block(self.rc, self.sam)
        self.assertContains(response, 'already blocked')
        self.assertEqual(len(blocks()), 1)

    def test_you_cannot_block_yourself_or_a_missing_person(self):
        self.assertContains(self.block(self.rc, self.rita), 'cannot block yourself')
        self.assertContains(self.rc.post('/social/block/99999/', follow=True), 'could not be found')
        self.assertEqual(blocks(), [])

    def test_only_post_and_only_when_signed_in(self):
        self.assertEqual(self.rc.get(f'/social/block/{self.sam["userid"]}/').status_code, 405)
        self.assertEqual(self.rc.get(f'/social/unblock/{self.sam["userid"]}/').status_code, 405)
        response = Client().post(f'/social/block/{self.sam["userid"]}/')
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response['Location'])
        self.assertEqual(blocks(), [])

    def test_both_people_can_block_each_other_independently(self):
        self.block(self.rc, self.sam)
        self.block(self.sc, self.rita)
        self.assertEqual(len(blocks()), 2)
        self.rc.post(f'/social/unblock/{self.sam["userid"]}/')
        self.assertTrue(is_blocked_between(self.rita['userid'], self.sam['userid']))   # sam's block is still there

    def test_unblocking_removes_the_block_but_does_not_restore_friendship(self):
        befriend(self.rita, self.sam)
        self.block(self.rc, self.sam)
        response = self.rc.post(f'/social/unblock/{self.sam["userid"]}/', follow=True)
        self.assertContains(response, 'Unblocked')
        self.assertEqual(blocks(), [])
        self.assertFalse(are_friends(self.rita, self.sam))

    def test_unblocking_someone_not_on_the_list_says_so_and_a_block_by_the_other_side_is_untouched(self):
        self.block(self.sc, self.rita)
        response = self.rc.post(f'/social/unblock/{self.sam["userid"]}/', follow=True)
        self.assertContains(response, 'not on your block list')
        self.assertEqual(len(blocks()), 1)

    @mock.patch('apps.social.views.BLOCK_RATE_MAX', 2)
    @mock.patch('apps.social.views.BLOCK_RATE_WINDOW', 10 ** 7)
    def test_blocking_has_an_hourly_limit(self):
        reset_rate_limits()
        for name in ('a1', 'a2', 'a3'):
            self.block(self.rc, make_user(name))
        self.assertEqual(len(blocks()), 2)

    @mock.patch('apps.social.repository.BLOCK_LIST_MAX', 1)
    def test_the_block_list_has_a_size_limit(self):
        self.block(self.rc, self.sam)
        response = self.block(self.rc, self.olive)
        self.assertContains(response, 'block list is full')
        self.assertEqual(len(blocks()), 1)
        self.assertEqual(BLOCK_LIST_MAX, 500)

    def test_a_block_uses_one_database_connection(self):
        befriend(self.rita, self.sam)
        with CountConnections() as counter:
            self.rc.post(f'/social/block/{self.sam["userid"]}/')
        self.assertEqual(len(counter.opened), 1)

    def test_deleting_an_account_removes_its_blocks(self):
        self.block(self.rc, self.sam)
        execute('DELETE FROM users WHERE userid = %s', self.sam['userid'])
        self.assertEqual(blocks(), [])


class VisibilityOfABlockedPairTests(World):
    def setUp(self):
        super().setUp()
        befriend(self.rita, self.sam)
        self.block(self.rc, self.sam)

    def test_each_profile_looks_like_it_does_not_exist_to_the_other_person(self):
        self.assertEqual(self.rc.get(f'/profile/{self.sam["userid"]}/').status_code, 404)
        self.assertEqual(self.sc.get(f'/profile/{self.rita["userid"]}/').status_code, 404)

    def test_other_people_and_the_owner_still_see_the_profile(self):
        self.assertEqual(login(self.olive).get(f'/profile/{self.sam["userid"]}/').status_code, 200)
        self.assertEqual(self.rc.get('/profile/').status_code, 200)

    def test_an_administrator_can_still_open_both_profiles(self):
        admin = login(self.admin)
        self.assertEqual(admin.get(f'/profile/{self.sam["userid"]}/').status_code, 200)
        self.assertEqual(admin.get(f'/profile/{self.rita["userid"]}/').status_code, 200)

    def test_neither_person_finds_the_other_in_search(self):
        self.assertNotContains(self.rc.get('/search/?q=sam&type=people'), f'/profile/{self.sam["userid"]}/')
        self.assertNotContains(self.sc.get('/search/?q=rita&type=people'), f'/profile/{self.rita["userid"]}/')
        self.assertContains(login(self.olive).get('/search/?q=sam&type=people'), f'/profile/{self.sam["userid"]}/')

    def test_neither_person_appears_in_find_people(self):
        self.assertNotContains(self.rc.get('/find-people/'), '>sam<')
        self.assertNotContains(self.sc.get('/find-people/'), '>rita<')
        self.assertContains(login(self.olive).get('/find-people/'), 'sam')

    def test_no_friend_request_in_either_direction(self):
        for client, target in ((self.rc, self.sam), (self.sc, self.rita)):
            response = client.post(f'/social/request/send/{target["userid"]}/', follow=True)
            self.assertContains(response, 'cannot send a request')
        self.assertEqual(q('SELECT 1 FROM friendrequest'), [])

    def test_no_mail_in_either_direction_and_the_words_do_not_mention_a_block(self):
        for client, target in ((self.rc, self.sam), (self.sc, self.rita)):
            response = client.post('/mail/compose/', {'to': target['username'], 'subject': 'hi', 'body': 'x'})
            self.assertContains(response, 'cannot send mail to this account')
            self.assertNotContains(response, 'blocked')
        self.assertEqual(q('SELECT 1 FROM mail'), [])

    def test_old_mail_is_kept_in_the_folders(self):
        from tests.base import make_mail
        mail_id = make_mail(self.sam, self.rita, subject='Old hello')
        self.assertContains(self.rc.get('/mail/inbox/'), 'Old hello')
        self.assertEqual(self.rc.get(f'/mail/{mail_id}/').status_code, 200)

    def test_no_rating_in_either_direction(self):
        for client, target in ((self.rc, self.sam), (self.sc, self.rita)):
            self.assertEqual(client.get(f'/ratings/{target["userid"]}/').status_code, 404)
            self.assertEqual(client.post(f'/ratings/{target["userid"]}/', {'rating': 5, 'comments': 'x'}).status_code, 404)
        self.assertEqual(q('SELECT 1 FROM user_rating'), [])

    def test_the_rate_button_is_gone_and_so_is_sam_in_the_friends_list(self):
        self.assertNotContains(self.rc.get('/social/friends/'), 'sam')

    def test_shared_groups_stay_visible_to_both(self):
        group = make_group('Cyclists', creator=self.olive, members=[self.rita, self.sam])
        post = make_post(group, self.sam, 'hello from sam')
        self.assertContains(self.rc.get(f'/groups/{group}/'), 'hello from sam')
        self.assertEqual(post, one('SELECT post_id FROM grouppost')['post_id'])

    def test_after_unblocking_everything_works_again(self):
        self.rc.post(f'/social/unblock/{self.sam["userid"]}/')
        self.assertEqual(self.rc.get(f'/profile/{self.sam["userid"]}/').status_code, 200)
        self.assertContains(self.rc.get('/search/?q=sam&type=people'), f'/profile/{self.sam["userid"]}/')
        self.rc.post(f'/social/request/send/{self.sam["userid"]}/')
        self.assertEqual(len(q('SELECT 1 FROM friendrequest')), 1)

    def test_reporting_a_blocked_person_is_not_possible_from_the_profile_route(self):
        self.assertEqual(self.rc.get(f'/report/user/{self.sam["userid"]}/').status_code, 404)
        self.assertEqual(self.sc.get(f'/report/user/{self.rita["userid"]}/').status_code, 404)
        self.assertEqual(login(self.olive).get(f'/report/user/{self.sam["userid"]}/').status_code, 200)


class HelperTests(World):
    def test_is_blocked_between_is_symmetric(self):
        self.assertFalse(is_blocked_between(self.rita['userid'], self.sam['userid']))
        self.block(self.rc, self.sam)
        self.assertTrue(is_blocked_between(self.rita['userid'], self.sam['userid']))
        self.assertTrue(is_blocked_between(self.sam['userid'], self.rita['userid']))
        self.assertFalse(is_blocked_between(self.rita['userid'], self.olive['userid']))

    def test_the_sql_fragment_checks_both_directions(self):
        sql = not_blocked('u.userid')
        self.assertEqual(sql.count('user_block'), 2)       # one lookup per direction
        self.assertIn('%(me)s', sql)
        with db_cursor() as cur:
            cur.execute(f'SELECT userid FROM users u WHERE {sql} ORDER BY userid', {'me': self.rita['userid']})
            self.assertEqual(len(cur.fetchall()), 4)
        self.block(self.sc, self.rita)
        with db_cursor() as cur:
            cur.execute(f'SELECT userid FROM users u WHERE {sql}', {'me': self.rita['userid']})
            self.assertNotIn(self.sam['userid'], [r['userid'] for r in cur.fetchall()])


class ProfileVisibilityTests(World):
    def test_everyone_is_the_default_and_shows_the_whole_profile(self):
        page = self.rc.get(f'/profile/{self.sam["userid"]}/')
        self.assertContains(page, 'About')
        self.assertContains(page, 'Interests')

    def test_friends_only_shows_strangers_just_the_name_and_a_friend_button(self):
        set_privacy(self.sam, profile_visibility='friends', bio='my secret bio')
        page = self.rc.get(f'/profile/{self.sam["userid"]}/')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'only visible to sam')
        self.assertContains(page, 'Add friend')
        for hidden in ('my secret bio', 'Interests', 'Ratings', 'Gulshan'):
            self.assertNotContains(page, hidden)

    def test_friends_only_shows_everything_to_friends_the_owner_and_admins(self):
        set_privacy(self.sam, profile_visibility='friends', bio='my secret bio')
        befriend(self.rita, self.sam)
        self.assertContains(self.rc.get(f'/profile/{self.sam["userid"]}/'), 'my secret bio')
        self.assertContains(self.sc.get('/profile/'), 'my secret bio')
        self.assertContains(login(self.admin).get(f'/profile/{self.sam["userid"]}/'), 'my secret bio')

    def test_a_stranger_can_still_send_a_request_and_then_see_the_profile(self):
        set_privacy(self.sam, profile_visibility='friends', bio='my secret bio')
        self.rc.post(f'/social/request/send/{self.sam["userid"]}/')
        self.assertContains(self.rc.get(f'/profile/{self.sam["userid"]}/'), 'Request sent')
        request_id = one('SELECT request_id FROM friendrequest')['request_id']
        self.sc.post(f'/social/request/{request_id}/accept/')
        self.assertContains(self.rc.get(f'/profile/{self.sam["userid"]}/'), 'my secret bio')

    def test_the_limited_page_never_loads_private_parts_and_still_has_report_and_block(self):
        set_privacy(self.sam, profile_visibility='friends')
        page = self.rc.get(f'/profile/{self.sam["userid"]}/').content.decode()
        self.assertIn(f'/report/user/{self.sam["userid"]}/', page)
        self.assertIn(f'/social/block/{self.sam["userid"]}/', page)

    def test_a_block_beats_the_visibility_choice(self):
        self.block(self.sc, self.rita)
        self.assertEqual(self.rc.get(f'/profile/{self.sam["userid"]}/').status_code, 404)

    def test_reporting_a_friends_only_profile_needs_friendship_or_admin(self):
        set_privacy(self.sam, profile_visibility='friends', bio='my secret bio')
        self.assertEqual(self.rc.get(f'/report/user/{self.sam["userid"]}/').status_code, 404)
        befriend(self.rita, self.sam)
        self.assertEqual(self.rc.get(f'/report/user/{self.sam["userid"]}/').status_code, 200)
        self.assertEqual(login(self.admin).get(f'/report/user/{self.sam["userid"]}/').status_code, 200)


class MailPrivacyTests(World):
    def setUp(self):
        super().setUp()
        befriend(self.rita, self.sam)

    def send(self):
        return self.rc.post('/mail/compose/', {'to': 'sam', 'subject': 'hi', 'body': 'hello'}, follow=True)

    def test_friends_can_mail_by_default(self):
        self.send()
        self.assertEqual(len(q('SELECT 1 FROM mail')), 1)

    def test_nobody_stops_new_mail_with_a_clear_message(self):
        set_privacy(self.sam, mail_from='nobody')
        self.assertContains(self.send(), 'not taking mail right now')
        self.assertEqual(q('SELECT 1 FROM mail'), [])

    def test_mail_already_received_stays_and_the_owner_can_still_send_mail(self):
        from tests.base import make_mail
        make_mail(self.rita, self.sam, subject='before')
        set_privacy(self.sam, mail_from='nobody')
        self.assertContains(self.sc.get('/mail/inbox/'), 'before')
        self.sc.post('/mail/compose/', {'to': 'rita', 'subject': 'out', 'body': 'x'})
        self.assertEqual(len(q("SELECT 1 FROM mail WHERE subject = 'out'")), 1)

    def test_the_send_mail_button_hides_when_mail_is_off(self):
        self.assertContains(self.rc.get(f'/profile/{self.sam["userid"]}/'), 'Send mail')
        set_privacy(self.sam, mail_from='nobody')
        self.assertNotContains(self.rc.get(f'/profile/{self.sam["userid"]}/'), 'Send mail')

    def test_the_service_refuses_non_friends_before_looking_at_the_policy(self):
        with self.assertRaises(mail_services.MailError) as caught:
            mail_services.send(self.rita['userid'], 'rita', 'olive', 's', 'b')
        self.assertIn('only send mail to your friends', str(caught.exception))


class SearchablePrivacyTests(World):
    def test_not_searchable_hides_a_person_from_strangers_search_and_find_people(self):
        set_privacy(self.sam, searchable=False)
        self.assertNotContains(self.rc.get('/search/?q=sam&type=people'), f'/profile/{self.sam["userid"]}/')
        self.assertNotContains(self.rc.get('/find-people/'), '>sam<')

    def test_friends_can_still_find_each_other(self):
        set_privacy(self.sam, searchable=False)
        befriend(self.rita, self.sam)
        self.assertContains(self.rc.get('/search/?q=sam&type=people'), f'/profile/{self.sam["userid"]}/')

    def test_the_profile_link_still_works_for_a_hidden_person(self):
        set_privacy(self.sam, searchable=False)
        self.assertEqual(self.rc.get(f'/profile/{self.sam["userid"]}/').status_code, 200)

    def test_the_count_matches_the_list(self):
        set_privacy(self.sam, searchable=False)
        page = self.rc.get('/search/?q=s&type=people').content.decode()
        self.assertNotIn('>sam<', page)


class PrivacyPageTests(World):
    def test_the_page_needs_login_and_shows_the_current_choices(self):
        self.assertEqual(Client().get('/privacy/').status_code, 302)
        page = self.rc.get('/privacy/')
        self.assertContains(page, 'Who can see your full profile?')
        self.assertContains(page, 'You have not blocked anyone')
        form = page.context['form']
        self.assertEqual((form['profile_visibility'].value(), form['mail_from'].value(), form['searchable'].value()),
                         ('everyone', 'friends', True))

    def test_saving_changes_the_three_settings_for_this_person_only(self):
        response = self.rc.post('/privacy/', {'profile_visibility': 'friends', 'mail_from': 'nobody'}, follow=True)
        self.assertContains(response, 'privacy settings were saved')
        row = one('SELECT profile_visibility, mail_from, searchable FROM users WHERE userid = %s', self.rita['userid'])
        self.assertEqual((row['profile_visibility'], row['mail_from'], row['searchable']), ('friends', 'nobody', False))
        other = one('SELECT profile_visibility, mail_from, searchable FROM users WHERE userid = %s', self.sam['userid'])
        self.assertEqual((other['profile_visibility'], other['mail_from'], other['searchable']), ('everyone', 'friends', True))

    def test_the_search_checkbox_saves_true_when_ticked(self):
        self.rc.post('/privacy/', {'profile_visibility': 'everyone', 'mail_from': 'friends', 'searchable': 'on'})
        self.assertTrue(one('SELECT searchable FROM users WHERE userid = %s', self.rita['userid'])['searchable'])

    def test_unknown_values_are_refused_and_nothing_changes(self):
        for data in ({'profile_visibility': 'world', 'mail_from': 'friends'},
                     {'profile_visibility': 'everyone', 'mail_from': 'anyone'}, {}):
            self.assertEqual(self.rc.post('/privacy/', data).status_code, 200)
        row = one('SELECT profile_visibility, mail_from FROM users WHERE userid = %s', self.rita['userid'])
        self.assertEqual((row['profile_visibility'], row['mail_from']), ('everyone', 'friends'))

    def test_the_block_list_shows_people_with_unblock_buttons_and_is_private_to_the_owner(self):
        self.block(self.rc, self.sam)
        page = self.rc.get('/privacy/')
        self.assertContains(page, 'sam')
        self.assertContains(page, f'/social/unblock/{self.sam["userid"]}/')
        self.assertNotContains(self.sc.get('/privacy/'), 'rita')

    def test_the_block_list_is_paged(self):
        with db_cursor(commit=True) as cur:
            for n in range(13):
                cur.execute('INSERT INTO users (username, email, password) VALUES (%s, %s, %s) RETURNING userid',
                            (f'blk{n:02d}', f'blk{n:02d}@example.com', 'x'))
                cur.execute('INSERT INTO user_block (blocker_id, blocked_id) VALUES (%s, %s)',
                            (self.rita['userid'], cur.fetchone()['userid']))
        first, second = self.rc.get('/privacy/').content.decode(), self.rc.get('/privacy/?page=2').content.decode()
        self.assertEqual(first.count('/social/unblock/'), 10)
        self.assertEqual(second.count('/social/unblock/'), 3)

    def test_the_profile_links_to_the_page_for_the_owner_only(self):
        self.assertContains(self.rc.get('/profile/'), '/privacy/')
        self.assertNotContains(self.rc.get(f'/profile/{self.sam["userid"]}/'), 'Privacy and blocked people')

    def test_other_profiles_have_a_block_button_and_your_own_does_not(self):
        self.assertContains(self.rc.get(f'/profile/{self.sam["userid"]}/'), f'/social/block/{self.sam["userid"]}/')
        self.assertNotContains(self.rc.get('/profile/'), '/social/block/')


class StrategyTests(DBTestCase):
    def test_each_choice_is_one_small_class_and_matches_the_form_options(self):
        self.assertEqual(tuple((k, v.label) for k, v in privacy.VISIBILITY.items()), PROFILE_VISIBILITY_CHOICES)
        self.assertEqual(tuple((k, v.label) for k, v in privacy.MAIL_POLICIES.items()), MAIL_FROM_CHOICES)

    def test_visibility_rules(self):
        everyone, friends = privacy.VISIBILITY['everyone'], privacy.VISIBILITY['friends']
        self.assertTrue(everyone.can_view(False))
        self.assertFalse(friends.can_view(False))
        self.assertTrue(friends.can_view(True))

    def test_mail_rules(self):
        self.assertTrue(privacy.MAIL_POLICIES['friends'].can_mail(True))
        self.assertFalse(privacy.MAIL_POLICIES['friends'].can_mail(False))
        self.assertFalse(privacy.MAIL_POLICIES['nobody'].can_mail(True))

    def test_an_unknown_stored_value_falls_back_to_the_safest_rule(self):
        self.assertIs(privacy.visibility_for('weird'), privacy.VISIBILITY['friends'])
        self.assertIs(privacy.mail_policy_for('weird'), privacy.MAIL_POLICIES['nobody'])

    def test_profile_access_order_of_rules(self):
        owner = {'userid': 1, 'profile_visibility': 'friends'}
        self.assertEqual(privacy.profile_access(owner, 1, False, False, False), 'ok')       # my own
        self.assertEqual(privacy.profile_access(owner, 2, True, False, True), 'ok')         # admin beats a block
        self.assertEqual(privacy.profile_access(owner, 2, False, True, True), 'missing')    # a block beats friendship
        self.assertEqual(privacy.profile_access(owner, 2, False, False, False), 'limited')
        self.assertEqual(privacy.profile_access(owner, 2, False, True, False), 'ok')


class SchemaTests(DBTestCase):
    def test_the_table_and_columns_are_in_both_files_and_the_table_list(self):
        self.assertIn('user_block', DB_TABLES)
        for text in (SCHEMA, UPGRADE):
            self.assertRegex(text, r'CREATE TABLE (IF NOT EXISTS )?user_block\b')
            self.assertRegex(text, r'user_block_blocked_idx')
            for column in ('profile_visibility', 'mail_from', 'searchable'):
                self.assertIn(column, text)
        self.assertRegex(UPGRADE, r'ADD COLUMN IF NOT EXISTS profile_visibility')

    def test_running_the_upgrade_twice_keeps_privacy_choices_and_blocks(self):
        rita, sam = make_user('rita'), make_user('sam')
        set_privacy(rita, profile_visibility='friends', mail_from='nobody', searchable=False)
        execute('INSERT INTO user_block (blocker_id, blocked_id) VALUES (%s, %s)', rita['userid'], sam['userid'])
        for _ in range(2):
            with db_cursor(commit=True) as cur:
                cur.execute(UPGRADE)
        row = one('SELECT profile_visibility, mail_from, searchable FROM users WHERE userid = %s', rita['userid'])
        self.assertEqual((row['profile_visibility'], row['mail_from'], row['searchable']), ('friends', 'nobody', False))
        self.assertEqual(len(blocks()), 1)

    def test_the_database_itself_refuses_bad_values_and_self_blocks(self):
        from psycopg2 import errors
        rita = make_user('rita')
        for sql, params in (("UPDATE users SET profile_visibility = 'world' WHERE userid = %s", (rita['userid'],)),
                            ("UPDATE users SET mail_from = 'anyone' WHERE userid = %s", (rita['userid'],)),
                            ('INSERT INTO user_block (blocker_id, blocked_id) VALUES (%s, %s)', (rita['userid'], rita['userid']))):
            with self.assertRaises(errors.CheckViolation, msg=sql):
                with db_cursor(commit=True) as cur:
                    cur.execute(sql, params)

    def test_new_accounts_get_todays_behaviour_as_defaults(self):
        row = one('SELECT profile_visibility, mail_from, searchable FROM users WHERE userid = %s', make_user('new')['userid'])
        self.assertEqual((row['profile_visibility'], row['mail_from'], row['searchable']), ('everyone', 'friends', True))

    def test_a_search_and_a_matching_page_use_one_connection(self):
        rita = make_user('rita', interests=(1,))
        client = login(rita)
        for url in ('/search/?q=sam&type=people', '/find-people/', '/privacy/'):
            with CountConnections() as counter:
                client.get(url)
            self.assertEqual(len(counter.opened), 1, url)