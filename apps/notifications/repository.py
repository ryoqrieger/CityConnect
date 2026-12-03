"""All SQL for notifications."""
from psycopg2.extras import execute_values

from apps.core.db import db_cursor


def insert(notification):
    with db_cursor(commit=True) as cur:
        cur.execute("""INSERT INTO notification (recipient_id, notif_type, message, url)
                       VALUES (%s, %s, %s, %s)""",
                    (notification.recipient_id, notification.notif_type, notification.message, notification.url))


def insert_many(notifications):
    """Store many notifications in one transaction (one round trip)."""
    rows = [(n.recipient_id, n.notif_type, n.message, n.url) for n in notifications]
    if not rows:
        return
    with db_cursor(commit=True) as cur:
        execute_values(cur, "INSERT INTO notification (recipient_id, notif_type, message, url) VALUES %s", rows)


def count_all(me):
    with db_cursor() as cur:
        cur.execute('SELECT COUNT(*) AS n FROM notification WHERE recipient_id = %s', (me,))
        return cur.fetchone()['n']


def list_page(me, limit, offset):
    with db_cursor() as cur:
        cur.execute("""SELECT notification_id, notif_type, message, url, is_read, created_at
                       FROM notification WHERE recipient_id = %s
                       ORDER BY created_at DESC, notification_id DESC
                       LIMIT %s OFFSET %s""", (me, limit, offset))
        return cur.fetchall()


def open_notification(me, notification_id):
    """Mark my notification as read and return its link, or None when it is not mine / gone."""
    with db_cursor(commit=True) as cur:
        cur.execute("""UPDATE notification SET is_read = TRUE
                       WHERE notification_id = %s AND recipient_id = %s
                       RETURNING url""", (notification_id, me))
        row = cur.fetchone()
        return None if row is None else row['url']


def mark_all_read(me):
    with db_cursor(commit=True) as cur:
        cur.execute('UPDATE notification SET is_read = TRUE WHERE recipient_id = %s AND NOT is_read', (me,))
        return cur.rowcount


def delete(me, notification_id):
    with db_cursor(commit=True) as cur:
        cur.execute('DELETE FROM notification WHERE notification_id = %s AND recipient_id = %s',
                    (notification_id, me))
        return cur.rowcount == 1


def delete_read(me):
    with db_cursor(commit=True) as cur:
        cur.execute('DELETE FROM notification WHERE recipient_id = %s AND is_read', (me,))
        return cur.rowcount