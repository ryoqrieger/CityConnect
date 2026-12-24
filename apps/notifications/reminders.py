"""
Event reminders.

`send_event_reminders()` finds events that start within EVENT_REMINDER_HOURS and have not been
reminded yet, and tells everybody going to them. Each event is claimed with one UPDATE in the same
transaction that stores its notifications, so running the command twice (or two copies at once)
can never remind anybody twice, and a crash half-way leaves the event unclaimed for the next run.
"""
from datetime import timedelta

from psycopg2.extras import execute_values

from apps.core.components import EVENT_REMINDER_HOURS
from apps.core.db import db_cursor
from apps.core.utils import local_now
from apps.notifications.factory import notification_factory


def _when(event_datetime, now):
    """'today at 18:30' or 'tomorrow at 09:00' (24-hour clock, no platform-specific strftime)."""
    day = 'today' if event_datetime.date() == now.date() else 'tomorrow'
    return f'{day} at {event_datetime:%H:%M}'


def send_event_reminders(now=None):
    """Returns (events_reminded, notifications_stored)."""
    now = now or local_now()
    events = notifications = 0
    with db_cursor() as cur:
        cur.execute("""SELECT event_id FROM event
                       WHERE reminders_sent_at IS NULL
                         AND (event_date + event_time) > %(now)s
                         AND (event_date + event_time) <= %(until)s
                       ORDER BY event_id""",
                    {'now': now, 'until': now + timedelta(hours=EVENT_REMINDER_HOURS)})
        candidates = [row['event_id'] for row in cur.fetchall()]

    for event_id in candidates:
        with db_cursor(commit=True) as cur:
            cur.execute("""UPDATE event SET reminders_sent_at = clock_timestamp()
                           WHERE event_id = %s AND reminders_sent_at IS NULL
                           RETURNING event_name, (event_date + event_time) AS starts_at""", (event_id,))
            event = cur.fetchone()
            if event is None:
                continue                      # someone else claimed it first
            cur.execute('SELECT userid FROM event_participation WHERE event_id = %s ORDER BY userid', (event_id,))
            rows = [notification_factory.create('event_reminder', p['userid'], event_id=event_id,
                                                event_name=event['event_name'],
                                                when=_when(event['starts_at'], now))
                    for p in cur.fetchall()]
            if rows:
                execute_values(cur, 'INSERT INTO notification (recipient_id, notif_type, message, url) VALUES %s',
                               [(n.recipient_id, n.notif_type, n.message, n.url) for n in rows])
            events += 1
            notifications += len(rows)
    return events, notifications