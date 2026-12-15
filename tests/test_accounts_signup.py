"""Sign-up with an emailed one-time code, plus the email Adapter and the services Singleton."""
import re
import time
from unittest import mock

from django.conf import settings
from django.core import mail
from django.test import Client

from apps.core.email_service import EmailAdapter, EmailService
from apps.core.services import ServiceRegistry, services
from tests.base import CITY_A, INTERESTS, NB_A, NB_B, PASSWORD, DBTestCase, make_user, one, q


def form(**over):
    data = {'username': 'newbie', 'email': 'newbie@example.com', 'gender': 'Male', 'city': str(CITY_A),
            'neighborhood': str(NB_A), 'interests': [str(INTERESTS[0]), str(INTERESTS[1])],
            'password': 'Str0ngPass!', 'password2': 'Str0ngPass!'}
    data.update(over)
    return data


def code_from(message):
    return re.search(r'code is: (\d{6})', message.body).group(1)


class DesignPatternTests(DBTestCase):
    def test_service_registry_is_a_singleton(self):
        self.assertIs(ServiceRegistry(), services)
        self.assertIs(services.email, services.email)

    def test_email_adapter_has_one_abstract_method(self):
        self.assertEqual(EmailAdapter.__abstractmethods__, {'send'})


class SignupValidationTests(DBTestCase):
    def setUp(self):
        super().setUp()
        make_user('ria', email='ria@example.com')

    def assertRejected(self, text, **over):
        r = Client().post('/signup/', form(**over))
        self.assertEqual(r.status_code, 200)
        self.assertIn(text.encode(), r.content)
        self.assertEqual(len(mail.outbox), 0)

    def test_page_has_chips_and_neighborhood_url(self):
        html = Client().get('/signup/').content.decode()
        self.assertIn('class="chip"', html)
        self.assertIn('data-neighborhood-url="/neighborhoods/"', html)

    def test_neighborhoods_json(self):
        c = Client()
        names = [n['name'] if 'name' in n else n for n in c.get(f'/neighborhoods/?city={CITY_A}').json()['neighborhoods']]
        self.assertEqual(len(names), 2)
        self.assertEqual(c.get('/neighborhoods/?city=abc').status_code, 400)

    def test_duplicate_username_any_case(self):
        self.assertRejected('already taken', username='ria')
        self.assertRejected('already taken', username='RIA')

    def test_duplicate_email_any_case(self):
        self.assertRejected('already exists', email='RIA@example.com')

    def test_username_rules(self):
        self.assertRejected('letters, numbers', username='a b')
        self.assertRejected('least 3', username='ab')

    def test_password_rules(self):
        self.assertRejected('entirely numeric', password='12345678', password2='12345678')
        self.assertRejected('at least 8', password='Short1!', password2='Short1!')
        self.assertRejected('do not match', password2='different1')
        self.assertRejected('same as your username', username='longname1', password='longname1', password2='longname1')

    def test_needs_interest_and_gender(self):
        self.assertRejected('at least one interest', interests=[])
        self.assertRejected('required', gender='')

    def test_neighborhood_must_belong_to_the_city(self):
        self.assertRejected('valid choice', neighborhood=str(NB_B))

    def test_csrf_is_enforced(self):
        self.assertEqual(Client(enforce_csrf_checks=True).post('/signup/', form()).status_code, 403)


class SignupFlowTests(DBTestCase):
    def start(self, client=None, **over):
        client = client or Client()
        return client, client.post('/signup/', form(**over))

    def test_full_signup_creates_the_account_and_signs_in(self):
        c, r = self.start()
        self.assertEqual((r.status_code, r['Location']), (302, '/signup/verify/'))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['newbie@example.com'])
        self.assertIsNone(one("SELECT 1 AS x FROM users WHERE username = 'newbie'"), 'no account before verifying')
        pending = c.session['signup_pending']
        self.assertNotIn(code_from(mail.outbox[0]), str(pending))
        self.assertNotIn('Str0ngPass', str(pending))
        r = c.post('/signup/verify/', {'code': code_from(mail.outbox[0])})
        self.assertEqual((r.status_code, r['Location']), (302, '/dashboard/'))
        user = one("SELECT * FROM users WHERE username = 'newbie'")
        self.assertTrue(user['password'].startswith('pbkdf2_'))
        self.assertEqual((user['city_code'], user['postal_code'], user['is_admin'], user['is_restricted']),
                         (CITY_A, NB_A, False, False))
        self.assertEqual(len(q('SELECT 1 FROM user_interest WHERE userid = %s', user['userid'])), 2)
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn('Welcome', mail.outbox[1].subject)
        self.assertNotIn('signup_pending', c.session)
        self.assertIn('Hello, newbie', c.get('/dashboard/').content.decode())
        self.assertEqual(Client().post('/login/', {'username': 'newbie', 'password': 'Str0ngPass!'}).status_code, 302)

    def test_verify_page_needs_a_pending_signup(self):
        self.assertEqual(Client().get('/signup/verify/').status_code, 302)

    def test_wrong_and_malformed_codes(self):
        c, _ = self.start()
        real = code_from(mail.outbox[0])
        wrong = '000000' if real != '000000' else '111111'
        self.assertIn(b'not correct', c.post('/signup/verify/', {'code': wrong}).content)
        self.assertIn(b'6 digits', c.post('/signup/verify/', {'code': '12ab'}).content)

    def test_five_wrong_codes_cancel_the_signup(self):
        c, _ = self.start()
        for _ in range(5):
            r = c.post('/signup/verify/', {'code': '999999'})
        self.assertEqual((r.status_code, r['Location']), (302, '/signup/'))
        self.assertNotIn('signup_pending', c.session)

    def test_resend_has_a_cooldown_then_works(self):
        c, _ = self.start()
        c.post('/signup/resend/')
        self.assertEqual(len(mail.outbox), 1, 'cooldown blocks an immediate resend')
        session = c.session
        pending = session['signup_pending']
        pending['sent_at'] = time.time() - 400
        pending['expires'] = time.time() - 1
        session['signup_pending'] = pending
        session.save()
        c.cookies[settings.SESSION_COOKIE_NAME] = session.session_key  # the session is a cookie: hand over the new one
        self.assertIn(b'expired', c.post('/signup/verify/', {'code': code_from(mail.outbox[0])}).content)
        c.post('/signup/resend/')
        self.assertEqual(len(mail.outbox), 2)
        r = c.post('/signup/verify/', {'code': code_from(mail.outbox[1])})
        self.assertEqual(r['Location'], '/dashboard/')

    def test_email_failure_shows_a_friendly_error_and_stores_nothing(self):
        c = Client()
        with mock.patch('apps.core.email_service.send_mail', side_effect=Exception('smtp down')):
            r = c.post('/signup/', form())
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'could not send', r.content)
        self.assertNotIn('signup_pending', c.session)

    def test_a_failing_welcome_email_does_not_break_signup(self):
        c, _ = self.start()
        with mock.patch.object(EmailService, 'send_welcome', side_effect=Exception('x')):
            r = c.post('/signup/verify/', {'code': code_from(mail.outbox[0])})
        self.assertEqual(r['Location'], '/dashboard/')

    def test_username_taken_between_the_two_steps(self):
        c, _ = self.start()
        make_user('newbie', email='other@example.com')
        r = c.post('/signup/verify/', {'code': code_from(mail.outbox[0])})
        self.assertEqual((r.status_code, r['Location']), (302, '/signup/'))

    def test_sending_codes_to_one_address_is_rate_limited(self):
        for i in range(5):
            Client().post('/signup/', form(username=f'person{i}', email='same@example.com'))
        r = Client().post('/signup/', form(username='person9', email='same@example.com'))
        self.assertEqual(len(mail.outbox), 5)
        self.assertIn(b'Too many', r.content)

    def test_signed_in_people_skip_signup(self):
        c, _ = self.start()
        c.post('/signup/verify/', {'code': code_from(mail.outbox[0])})
        self.assertEqual(c.get('/signup/').status_code, 302)