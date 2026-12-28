"""All SQL for friends and friend requests."""
from psycopg2 import errors as pg_errors

from apps.core.blocking import is_blocked_between
from apps.core.components import BLOCK_LIST_MAX
from apps.core.db import db_cursor


def _find_blocker(cur, me, target_id):
    """Why a request cannot be sent, or None when it can."""
    cur.execute('SELECT userid, username, is_restricted FROM users WHERE userid = %s', (target_id,))
    target = cur.fetchone()
    if target is None:
        return 'missing', None
    if target['userid'] == me:
        return 'self', target
    if target['is_restricted']:
        return 'restricted', target
    if is_blocked_between(me, target_id, cur):
        return 'blocked', target
    cur.execute("""SELECT 1 FROM friendship
                   WHERE user1_id = LEAST(%s, %s) AND user2_id = GREATEST(%s, %s)""", (me, target_id, me, target_id))
    if cur.fetchone():
        return 'friends', target
    cur.execute("""SELECT 1 FROM friendrequest
                   WHERE status = 'pending'
                     AND LEAST(sender_id, receiver_id) = LEAST(%s, %s)
                     AND GREATEST(sender_id, receiver_id) = GREATEST(%s, %s)""", (me, target_id, me, target_id))
    if cur.fetchone():
        return 'pending', target
    return None, target


def send_request(me, target_id):
    """
    Returns (outcome, target_username). outcome is one of:
    'sent', 'self', 'missing', 'restricted', 'blocked', 'friends', 'pending'.
    The unique index on friendrequest also stops two clicks racing each other.
    """
    try:
        with db_cursor(commit=True) as cur:
            blocker, target = _find_blocker(cur, me, target_id)
            if blocker:
                return blocker, target['username'] if target else None
            cur.execute('INSERT INTO friendrequest (sender_id, receiver_id) VALUES (%s, %s)', (me, target_id))
            return 'sent', target['username']
    except pg_errors.UniqueViolation:
        return 'pending', None


# --- Friends ------------------------------------------------------------------
def count_friends(me):
    with db_cursor() as cur:
        cur.execute('SELECT COUNT(*) AS n FROM friendship WHERE %s IN (user1_id, user2_id)', (me,))
        return cur.fetchone()['n']


def list_friends(me, limit, offset):
    with db_cursor() as cur:
        cur.execute("""
            SELECT u.userid, u.username, (u.avatar_data IS NOT NULL) AS has_avatar,
                   c.city_name, n.area_name, f.created_at
            FROM friendship f
            JOIN users u ON u.userid = CASE WHEN f.user1_id = %(me)s THEN f.user2_id ELSE f.user1_id END
            LEFT JOIN city c ON c.city_code = u.city_code
            LEFT JOIN neighborhood n ON n.postal_code = u.postal_code
            WHERE %(me)s IN (f.user1_id, f.user2_id)
            ORDER BY LOWER(u.username), u.userid
            LIMIT %(limit)s OFFSET %(offset)s
        """, {'me': me, 'limit': limit, 'offset': offset})
        return cur.fetchall()


def unfriend(me, other_id):
    """True if a friendship existed and was removed."""
    with db_cursor(commit=True) as cur:
        cur.execute("""DELETE FROM friendship
                       WHERE user1_id = LEAST(%s, %s) AND user2_id = GREATEST(%s, %s)""",
                    (me, other_id, me, other_id))
        return cur.rowcount > 0


# --- Friend requests ------------------------------------------------------------
def pending_counts(me):
    with db_cursor() as cur:
        cur.execute("""SELECT COUNT(*) FILTER (WHERE receiver_id = %(me)s) AS received,
                              COUNT(*) FILTER (WHERE sender_id = %(me)s) AS sent
                       FROM friendrequest
                       WHERE status = 'pending' AND %(me)s IN (sender_id, receiver_id)""", {'me': me})
        return cur.fetchone()


def list_requests(me, direction, limit, offset):
    """Pending requests I received ('received') or sent ('sent'), newest first."""
    mine, theirs = ('receiver_id', 'sender_id') if direction == 'received' else ('sender_id', 'receiver_id')
    with db_cursor() as cur:
        cur.execute(f"""
            SELECT r.request_id, r.request_time, u.userid, u.username,
                   (u.avatar_data IS NOT NULL) AS has_avatar,
                   (SELECT n.area_name FROM neighborhood n WHERE n.postal_code = u.postal_code) AS area_name,
                   (SELECT c.city_name FROM city c WHERE c.city_code = u.city_code) AS city_name,
                   (SELECT COUNT(*) FROM user_interest a JOIN user_interest b
                      ON b.interest_id = a.interest_id AND b.userid = u.userid
                     WHERE a.userid = %(me)s) AS shared
            FROM friendrequest r
            JOIN users u ON u.userid = r.{theirs}
            WHERE r.{mine} = %(me)s AND r.status = 'pending'
            ORDER BY r.request_time DESC, r.request_id DESC
            LIMIT %(limit)s OFFSET %(offset)s
        """, {'me': me, 'limit': limit, 'offset': offset})  # column names above are fixed, not user input
        return cur.fetchall()


def accept_request(me, request_id):
    """
    Mark the request accepted AND create the friendship in one transaction.
    Only the receiver can accept, and only while it is still pending, so a
    double click (or two tabs) can never create anything twice.
    Returns the new friend's username, or None if the request is not available.
    """
    with db_cursor(commit=True) as cur:
        cur.execute("""UPDATE friendrequest SET status = 'accepted'
                       WHERE request_id = %s AND receiver_id = %s AND status = 'pending'
                       RETURNING sender_id""", (request_id, me))
        row = cur.fetchone()
        if row is None:
            return None
        cur.execute("""INSERT INTO friendship (user1_id, user2_id)
                       VALUES (LEAST(%s, %s), GREATEST(%s, %s)) ON CONFLICT DO NOTHING""",
                    (me, row['sender_id'], me, row['sender_id']))
        cur.execute('SELECT username FROM users WHERE userid = %s', (row['sender_id'],))
        return cur.fetchone()['username']


def get_request_sender(request_id):
    with db_cursor() as cur:
        cur.execute('SELECT sender_id FROM friendrequest WHERE request_id = %s', (request_id,))
        row = cur.fetchone()
        return row['sender_id'] if row else None


def decline_request(me, request_id):
    with db_cursor(commit=True) as cur:
        cur.execute("""UPDATE friendrequest SET status = 'declined'
                       WHERE request_id = %s AND receiver_id = %s AND status = 'pending'
                       RETURNING sender_id""", (request_id, me))
        return cur.fetchone() is not None


def cancel_request(me, request_id):
    """The sender takes back a pending request."""
    with db_cursor(commit=True) as cur:
        cur.execute("""DELETE FROM friendrequest
                       WHERE request_id = %s AND sender_id = %s AND status = 'pending'""", (request_id, me))
        return cur.rowcount > 0


def get_relationship(me, other_id):
    """
    How `me` relates to another user, for the buttons on their profile:
    ('friends'|'sent'|'received'|'none', request_id or None)
    """
    with db_cursor() as cur:
        cur.execute("""SELECT 1 FROM friendship
                       WHERE user1_id = LEAST(%s, %s) AND user2_id = GREATEST(%s, %s)""", (me, other_id, me, other_id))
        if cur.fetchone():
            return 'friends', None
        cur.execute("""SELECT request_id, sender_id FROM friendrequest
                       WHERE status = 'pending'
                         AND LEAST(sender_id, receiver_id) = LEAST(%s, %s)
                         AND GREATEST(sender_id, receiver_id) = GREATEST(%s, %s)""", (me, other_id, me, other_id))
        row = cur.fetchone()
        if row:
            return ('sent' if row['sender_id'] == me else 'received'), row['request_id']
        return 'none', None


# --- Blocking -----------------------------------------------------------------
def block_user(me, target_id):
    """
    Block someone. In ONE transaction the block is saved, the friendship ends and any waiting
    friend request between the two is deleted. Returns 'blocked', 'already', 'missing', 'self' or 'limit'.
    """
    if me == target_id:
        return 'self'
    with db_cursor(commit=True) as cur:
        cur.execute('SELECT 1 FROM users WHERE userid = %s', (target_id,))
        if cur.fetchone() is None:
            return 'missing'
        cur.execute('SELECT COUNT(*) AS n FROM user_block WHERE blocker_id = %s', (me,))
        if cur.fetchone()['n'] >= BLOCK_LIST_MAX:
            return 'limit'
        cur.execute("""INSERT INTO user_block (blocker_id, blocked_id) VALUES (%s, %s)
                       ON CONFLICT DO NOTHING""", (me, target_id))
        if cur.rowcount == 0:
            return 'already'
        cur.execute("""DELETE FROM friendship
                       WHERE user1_id = LEAST(%s, %s) AND user2_id = GREATEST(%s, %s)""",
                    (me, target_id, me, target_id))
        cur.execute("""DELETE FROM friendrequest
                       WHERE status = 'pending'
                         AND LEAST(sender_id, receiver_id) = LEAST(%s, %s)
                         AND GREATEST(sender_id, receiver_id) = GREATEST(%s, %s)""",
                    (me, target_id, me, target_id))
        # an invitation between the two must not come back if the block is lifted later
        cur.execute("""DELETE FROM group_invite
                       WHERE (userid = %s AND invited_by = %s) OR (userid = %s AND invited_by = %s)""",
                    (me, target_id, target_id, me))
        return 'blocked'


def unblock_user(me, target_id):
    """True when a block of mine was removed. Friendships and requests are not brought back."""
    with db_cursor(commit=True) as cur:
        cur.execute('DELETE FROM user_block WHERE blocker_id = %s AND blocked_id = %s', (me, target_id))
        return cur.rowcount > 0


def count_blocks(me):
    with db_cursor() as cur:
        cur.execute('SELECT COUNT(*) AS n FROM user_block WHERE blocker_id = %s', (me,))
        return cur.fetchone()['n']


def list_blocks(me, limit, offset):
    """The people I blocked, newest first."""
    with db_cursor() as cur:
        cur.execute("""SELECT u.userid, u.username, (u.avatar_data IS NOT NULL) AS has_avatar, b.created_at
                       FROM user_block b JOIN users u ON u.userid = b.blocked_id
                       WHERE b.blocker_id = %s
                       ORDER BY b.created_at DESC, u.userid
                       LIMIT %s OFFSET %s""", (me, limit, offset))
        return cur.fetchall()