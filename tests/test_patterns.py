"""One focused test class per design pattern the project uses."""
from abc import ABC
from unittest import mock

from django.contrib.messages.storage.fallback import FallbackStorage
from django.http import HttpResponse
from django.test import RequestFactory

from apps.accounts import matching
from apps.core import email_service
from apps.core.decorators import admin_required, login_required_custom, rate_limited
from apps.core.services import ServiceRegistry, services
from apps.notifications.factory import NotificationFactory, notification_factory
from tests.base import DBTestCase, login, make_user


class DecoratorPatternTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.rf = RequestFactory()

    def request(self, user, path='/x/'):
        r = self.rf.get(path)
        r.current_user = user
        r.session = {}
        r._messages = FallbackStorage(r)
        return r

    def test_login_required_wraps_a_view_and_keeps_its_name(self):
        @login_required_custom
        def view(request):
            """doc"""
            return HttpResponse('ok')
        self.assertEqual((view.__name__, view.__doc__), ('view', 'doc'))
        self.assertEqual(view(self.request(None)).status_code, 302)
        self.assertIn('next=', view(self.request(None, '/x/?a=1'))['Location'])
        self.assertEqual(view(self.request({'userid': 1})).status_code, 200)

    def test_admin_required_adds_a_second_layer(self):
        @admin_required
        def view(request):
            return HttpResponse('ok')
        self.assertEqual(view(self.request(None)).status_code, 302)
        self.assertEqual(view(self.request({'userid': 1, 'is_admin': False, 'unread_mail': 0, 'unread_notifications': 0, 'pending_requests': 0})).status_code, 403)
        self.assertEqual(view(self.request({'userid': 1, 'is_admin': True})).status_code, 200)

    def test_rate_limited_attaches_a_limiter_without_changing_the_response(self):
        seen = {}

        @rate_limited(max_attempts=2, window_seconds=60, scope='pattern-test')
        def view(request):
            seen['limiter'] = request.rate_limiter
            return HttpResponse('ok')
        self.assertEqual(view(self.rf.post('/x/', {'username': 'a'})).content, b'ok')
        self.assertTrue(hasattr(seen['limiter'], 'register_failure'))

    def test_decorators_stack(self):
        @login_required_custom
        @admin_required
        def view(request):
            return HttpResponse('ok')
        self.assertEqual(view(self.request({'userid': 1, 'is_admin': True})).status_code, 200)


class AdapterPatternTests(DBTestCase):
    def test_the_interface_cannot_be_used_directly(self):
        self.assertTrue(issubclass(email_service.EmailAdapter, ABC))
        with self.assertRaises(TypeError):
            email_service.EmailAdapter()

    def test_the_service_works_through_any_adapter(self):
        class Recorder(email_service.EmailAdapter):
            def __init__(self):
                self.sent = []

            def send(self, to_email, subject, body):
                self.sent.append((to_email, subject, body))
        rec = Recorder()
        svc = email_service.EmailService(rec)
        svc.send_otp('a@x.com', 'ria', '123456', 10)
        svc.send_welcome('a@x.com', 'ria')
        svc.send_password_reset('a@x.com', 'ria', 'http://l/', 30)
        self.assertEqual([s[0] for s in rec.sent], ['a@x.com'] * 3)
        self.assertIn('123456', rec.sent[0][2])
        self.assertIn('http://l/', rec.sent[2][2])

    def test_the_django_adapter_uses_the_configured_backend(self):
        from django.core import mail
        email_service.DjangoEmailAdapter().send('to@x.com', 'S', 'B')
        self.assertEqual((mail.outbox[0].to, mail.outbox[0].subject), (['to@x.com'], 'S'))

    def test_a_failing_adapter_raises_so_callers_can_handle_it(self):
        class Broken(email_service.EmailAdapter):
            def send(self, *a):
                raise OSError('smtp down')
        with self.assertRaises(OSError):
            email_service.EmailService(Broken()).send_welcome('a@x.com', 'ria')


class SingletonPatternTests(DBTestCase):
    def test_there_is_only_one_registry(self):
        self.assertIs(ServiceRegistry(), ServiceRegistry())
        self.assertIs(ServiceRegistry(), services)

    def test_the_email_service_is_built_once_and_shared(self):
        self.assertIs(services.email, ServiceRegistry().email)
        self.assertIsInstance(services.email, email_service.EmailService)
        self.assertIsInstance(services.email.adapter, email_service.DjangoEmailAdapter)


class StrategyPatternTests(DBTestCase):
    def test_each_scope_has_its_own_rule(self):
        loc = {'city_code': 1, 'postal_code': 1000}
        self.assertEqual(matching.get_strategy('city').location_filter(loc), ('u.city_code = %s', 1))
        self.assertEqual(matching.get_strategy('neighborhood').location_filter(loc), ('u.postal_code = %s', 1000))

    def test_unknown_scope_falls_back_to_city(self):
        for scope in (None, '', 'galaxy'):
            self.assertEqual(matching.get_strategy(scope).scope, 'city')

    def test_a_new_strategy_plugs_in_without_touching_the_caller(self):
        class Everyone(matching.LocationStrategy):
            scope, label = 'everyone', 'Everyone'

            def location_filter(self, location):
                return 'u.userid <> %s', 0
        a, b = make_user('a', interests=[1]), make_user('b', city=2, neighborhood=4000, interests=[1])
        matching.STRATEGIES['everyone'] = Everyone()
        try:
            strategy, _, pager, rows = matching.find_people(a['userid'], 'everyone', 1)
        finally:
            del matching.STRATEGIES['everyone']
        self.assertEqual((strategy.scope, [r['username'] for r in rows]), ('everyone', ['b']))

    def test_the_same_person_gets_different_results_per_strategy(self):
        me = make_user('me', interests=[1])
        make_user('near', interests=[1])
        make_user('citymate', neighborhood=1001, interests=[1])
        make_user('far', city=2, neighborhood=4000, interests=[1])
        names = lambda scope: sorted(r['username'] for r in matching.find_people(me['userid'], scope, 1)[3])
        self.assertEqual(names('neighborhood'), ['near'])
        self.assertEqual(names('city'), ['citymate', 'near'])

    def test_the_abstract_strategy_cannot_be_instantiated(self):
        with self.assertRaises(TypeError):
            matching.MatchStrategy()


class FactoryPatternTests(DBTestCase):
    def test_callers_ask_by_name_and_get_a_ready_notification(self):
        n = notification_factory.create('friend_request', 7, sender_name='ria')
        self.assertEqual((n.recipient_id, n.notif_type), (7, 'friend_request'))

    def test_a_fresh_factory_starts_empty_and_can_be_filled(self):
        factory = NotificationFactory()
        self.assertEqual(list(factory.types), [])
        factory.register(notification_factory._creators['friend_request'])
        self.assertEqual(list(factory.types), ['friend_request'])