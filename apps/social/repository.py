"""All SQL for friends and friend requests."""
from psycopg2 import errors as pg_errors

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
    'sent', 'self', 'missing', 'restricted', 'friends', 'pending'.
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