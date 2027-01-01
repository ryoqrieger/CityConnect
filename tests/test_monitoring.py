"""Sprint 12: error reporting to Sentry, and the GitHub Actions workflow."""
import json
import re
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.urls import reverse
from sentry_sdk.transport import Transport

from apps.core import monitoring
from tests.base import DBTestCase, login, make_user

ROOT = Path(settings.BASE_DIR)
FAKE_DSN = 'https://0123456789abcdef@o0.ingest.example.invalid/1'


class Recorder(Transport):
    """Stands in for the internet: keeps the reports instead of sending them."""

    def __init__(self):
        super().__init__()
        self.events = []

    def capture_envelope(self, envelope):
        event = envelope.get_event()
        if event:
            self.events.append(event)


class ScrubTests(DBTestCase):
    def test_emails_database_details_and_reset_links_are_cut_out(self):
        self.assertEqual(monitoring.clean('no mailbox for ria@example.com'), 'no mailbox for [email]')
        self.assertEqual(monitoring.clean('duplicate\nDETAIL:  Key (username)=(ria) exists.'), 'duplicate\n[removed]')
        self.assertEqual(monitoring.clean('https://x.app' + reverse('accounts:reset_password', args=['abc:123-xyz'])),
                         'https://x.app/reset-password/[removed]')

    def test_empty_or_broken_value_leaves_reporting_off(self):
        self.assertFalse(monitoring.start(''))
        with self.assertLogs('apps.core.monitoring', 'WARNING'):
            self.assertFalse(monitoring.start('not-a-dsn'))

    def test_a_real_error_is_reported_without_anything_about_the_person(self):
        me = make_user('secretname')
        client = login(me)
        client.raise_request_exception = False
        recorder = Recorder()
        self.assertTrue(monitoring.start(FAKE_DSN, transport=recorder))
        try:
            boom = RuntimeError('failed for hidden@example.com')
            with mock.patch('apps.core.search.count_people', side_effect=boom), self.assertLogs(level='ERROR'):
                client.get('/search/?q=privatewords', HTTP_USER_AGENT='SecretBrowser')
        finally:
            monitoring.stop()
        self.assertTrue(recorder.events, 'nothing was reported')
        report = json.dumps(recorder.events, default=str)
        self.assertIn('RuntimeError', report)
        for private in ('secretname', 'hidden@example.com', 'privatewords', 'SecretBrowser',
                        client.cookies['sessionid'].value):
            self.assertNotIn(private, report)

    def test_a_crash_nobody_caught_is_reported_once(self):
        client = login(make_user('crashme'))
        client.raise_request_exception = False
        recorder = Recorder()
        monitoring.start(FAKE_DSN, transport=recorder)
        try:
            with mock.patch('apps.core.views.render', side_effect=ZeroDivisionError('x')), self.assertLogs(level='ERROR'):
                self.assertEqual(client.get('/about/').status_code, 500)
        finally:
            monitoring.stop()
        self.assertEqual([e['exception']['values'][-1]['type'] for e in recorder.events], ['ZeroDivisionError'])
        self.assertNotIn('crashme', json.dumps(recorder.events, default=str))

    def test_the_check_command_explains_an_empty_value(self):
        with override_settings(SENTRY_DSN=''), self.assertRaisesMessage(CommandError, 'SENTRY_DSN is empty'):
            call_command('send_test_error')


class WorkflowTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.workflow = (ROOT / '.github' / 'workflows' / 'tests.yml').read_text(encoding='utf-8')

    def test_it_sets_every_value_the_settings_ask_for(self):
        source = (ROOT / 'config' / 'settings.py').read_text(encoding='utf-8')
        for name in re.findall(r"config\('([A-Z_]+)'", source) + ['TEST_DATABASE_URL']:
            self.assertRegex(self.workflow, rf'(?m)^      {name}:', name)

    def test_it_runs_the_tests_on_every_push(self):
        self.assertIn('  push:', self.workflow)
        self.assertIn('python manage.py run_tests', self.workflow)