"""
python manage.py send_test_error

Sends one harmless test report to Sentry, to check that SENTRY_DSN is right.
"""
import sentry_sdk
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.core import monitoring


class Command(BaseCommand):
    help = 'Send one test error report to Sentry.'

    def handle(self, *args, **options):
        if not settings.SENTRY_DSN:
            raise CommandError('SENTRY_DSN is empty, so error reporting is off. Paste the value into .env first.')
        if not monitoring.start(settings.SENTRY_DSN):
            raise CommandError('SENTRY_DSN is not a valid value. Copy it again from Sentry.')
        sentry_sdk.capture_message('CityConnect test error report', level='error')
        sentry_sdk.flush(timeout=10)
        self.stdout.write('Sent. Open your Sentry project: it should appear under Issues within a minute or two.')