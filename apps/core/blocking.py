"""
Blocking rules in one place. A block is quiet and mutual: once either person blocks the other,
neither can find, befriend, mail or rate the other, and each person's profile looks like it
does not exist. Shared groups and events are not touched, and an administrator can still open anything.
"""
from apps.core.db import db_cursor


def not_blocked(other, me='%(me)s'):
    """
    A SQL condition that is true when there is no block in EITHER direction between `me` and `other`.
    Both arguments are SQL expressions (a column or a named parameter), never user input.
    The few people `me` is blocked with are collected ONCE and each candidate is tested against that
    set, which is far cheaper than two lookups per candidate row on a big result.
    """
    return (f'{other} NOT IN (SELECT blocked_id FROM user_block WHERE blocker_id = {me}'
            f' UNION ALL SELECT blocker_id FROM user_block WHERE blocked_id = {me})')


_BLOCKED_SQL = """SELECT EXISTS (SELECT 1 FROM user_block
                                 WHERE (blocker_id = %(a)s AND blocked_id = %(b)s)
                                    OR (blocker_id = %(b)s AND blocked_id = %(a)s)) AS blocked"""


def is_blocked_between(a, b, cur=None):
    """
    True when either of the two people has blocked the other.
    Pass the caller's own `cur` when already inside a database transaction, so no second cursor is opened.
    """
    if cur is not None:
        cur.execute(_BLOCKED_SQL, {'a': a, 'b': b})
        return cur.fetchone()['blocked']
    with db_cursor() as own:
        return is_blocked_between(a, b, own)