"""All SQL for messages. A conversation is always between two friends."""
from apps.core.db import db_cursor

_PAIR = """((m.sender_id = %(me)s AND m.receiver_id = %(other)s)
          OR (m.sender_id = %(other)s AND m.receiver_id = %(me)s))"""


def get_peer(user_id):
    with db_cursor() as cur:
        cur.execute("""SELECT userid, username, is_restricted, (avatar_data IS NOT NULL) AS has_avatar
                       FROM users WHERE userid = %s""", (user_id,))
        return cur.fetchone()


def are_friends(me, other):
    with db_cursor() as cur:
        cur.execute("""SELECT 1 FROM friendship
                       WHERE user1_id = LEAST(%s, %s) AND user2_id = GREATEST(%s, %s)""", (me, other, me, other))
        return cur.fetchone() is not None


def list_conversations(me, limit, offset):
    """My friends, conversations with the newest message first, then friends not yet chatted with."""
    with db_cursor() as cur:
        cur.execute("""
            SELECT u.userid, u.username, (u.avatar_data IS NOT NULL) AS has_avatar,
                   lm.content AS last_content, lm.sender_id AS last_sender, lm.sent_at,
                   COALESCE(un.cnt, 0) AS unread
            FROM friendship f
            JOIN users u ON u.userid = CASE WHEN f.user1_id = %(me)s THEN f.user2_id ELSE f.user1_id END
            LEFT JOIN LATERAL (
                SELECT m.content, m.sender_id, m."timestamp" AS sent_at FROM message m
                WHERE """ + _PAIR.replace('%(other)s', 'u.userid') + """
                ORDER BY m.message_id DESC LIMIT 1) lm ON TRUE
            LEFT JOIN LATERAL (
                SELECT COUNT(*) AS cnt FROM message m
                WHERE m.sender_id = u.userid AND m.receiver_id = %(me)s AND NOT m.is_read) un ON TRUE
            WHERE %(me)s IN (f.user1_id, f.user2_id)
            ORDER BY lm.sent_at DESC NULLS LAST, LOWER(u.username), u.userid
            LIMIT %(limit)s OFFSET %(offset)s
        """, {'me': me, 'limit': limit, 'offset': offset})
        return cur.fetchall()


def fetch_latest(me, other, limit, before_id=None):
    """Up to `limit` messages older than before_id (or the newest), returned oldest first."""
    with db_cursor() as cur:
        cur.execute("""SELECT m.message_id, m.sender_id, m.content, m."timestamp" AS sent_at
                       FROM message m
                       WHERE """ + _PAIR + """ AND (%(before)s::int IS NULL OR m.message_id < %(before)s)
                       ORDER BY m.message_id DESC LIMIT %(limit)s""",
                    {'me': me, 'other': other, 'before': before_id, 'limit': limit + 1})
        rows = cur.fetchall()
    has_older = len(rows) > limit
    return list(reversed(rows[:limit])), has_older


def fetch_after(me, other, after_id, limit=200):
    with db_cursor() as cur:
        cur.execute("""SELECT m.message_id, m.sender_id, m.content, m."timestamp" AS sent_at
                       FROM message m
                       WHERE """ + _PAIR + """ AND m.message_id > %(after)s
                       ORDER BY m.message_id ASC LIMIT %(limit)s""",
                    {'me': me, 'other': other, 'after': after_id, 'limit': limit})
        return cur.fetchall()


def mark_read(me, other):
    """Everything `other` sent me is now read. Returns how many were unread."""
    with db_cursor(commit=True) as cur:
        cur.execute("""UPDATE message SET is_read = TRUE
                       WHERE receiver_id = %s AND sender_id = %s AND NOT is_read""", (me, other))
        return cur.rowcount


def unread_total(me):
    with db_cursor() as cur:
        cur.execute('SELECT COUNT(*) AS n FROM message WHERE receiver_id = %s AND NOT is_read', (me,))
        return cur.fetchone()['n']


def send_message(me, other, content):
    with db_cursor(commit=True) as cur:
        cur.execute("""INSERT INTO message (sender_id, receiver_id, content) VALUES (%s, %s, %s)
                       RETURNING message_id, sender_id, content, "timestamp" AS sent_at""", (me, other, content))
        return cur.fetchone()