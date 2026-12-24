"""
python manage.py send_event_reminders

Sends a "starts soon" notification to everybody going to an event that begins within the next
24 hours. Safe to run as often as you like (every event is reminded once). Run it every hour or so;
the Sprint 10 guide shows a free way to do that.
"""
from django.core.management.base import BaseCommand

from apps.notifications.reminders import send_event_reminders


class Command(BaseCommand):
    help = 'Remind people about events that start within the next 24 hours.'

    def handle(self, *args, **options):
        events, notifications = send_event_reminders()
        self.stdout.write(f'Reminded {notifications} people about {events} events.')