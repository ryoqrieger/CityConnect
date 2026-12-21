"""
The admin activity log: who did what in the admin panel.

record() is best-effort: a failed log write is logged to the console and never
undoes or blocks the admin action itself.
"""
import logging

from apps.core.db import db_cursor
from apps.core.search import like_pattern

logger = logging.getLogger(__name__)

TARGET_TYPES = ('all', 'user', 'group', 'event', 'post', 'comment', 'rating', 'report')

ACTION_LABELS = {
    'restrict_user': 'Restricted a user',
    'unrestrict_user': 'Lifted a restriction',
    'make_admin': 'Made an admin',
    'remove_admin': 'Removed admin rights',
    'delete_group': 'Deleted a group',
    'delete_event': 'Deleted an event',
    'delete_post': 'Deleted a post',
    'delete_comment': 'Deleted a comment',
    'delete_rating': 'Removed a rating',
    'resolve_report': 'Resolved a report',
    'dismiss_report': 'Dismissed a report',
}
USER_ACTION_NAMES = {
    'restrict': 'restrict_user', 'unrestrict': 'unrestrict_user',
    'make-admin': 'make_admin', 'remove-admin': 'remove_admin',
}


def record(admin_id, admin_name, action, target_type, target_id, target_label, details=''):
    """Write one log row. Returns True when it was stored."""
    try:
        with db_cursor(commit=True) as cur:
            cur.execute("""INSERT INTO admin_log (admin_id, admin_name, action, target_type, target_id,
                                                  target_label, details)
                           VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                        (admin_id, admin_name[:50], action, target_type, target_id,
                         (target_label or '')[:150], (details or '')[:250]))
    except Exception:
        logger.exception('Could not write the admin log (%s)', action)
        return False
    return True


def _where(q, target_type):
    where, params = ['TRUE'], {}
    if q:
        where.append('(l.admin_name ILIKE %(q)s OR l.target_label ILIKE %(q)s OR l.details ILIKE %(q)s)')
        params['q'] = like_pattern(q)[0]
    if target_type != 'all':
        where.append('l.target_type = %(t)s')
        params['t'] = target_type
    return ' AND '.join(where), params


def count_log(q, target_type):
    where, params = _where(q, target_type)
    with db_cursor() as cur:
        cur.execute(f'SELECT COUNT(*) AS n FROM admin_log l WHERE {where}', params)
        return cur.fetchone()['n']


def list_log(q, target_type, limit, offset):
    where, params = _where(q, target_type)
    params.update(limit=limit, offset=offset)
    with db_cursor() as cur:
        cur.execute(f"""SELECT l.log_id, l.admin_id, l.admin_name, l.action, l.target_type, l.target_id,
                               l.target_label, l.details, l.created_at
                        FROM admin_log l WHERE {where}
                        ORDER BY l.created_at DESC, l.log_id DESC
                        LIMIT %(limit)s OFFSET %(offset)s""", params)
        rows = cur.fetchall()
    for row in rows:
        row['label'] = ACTION_LABELS.get(row['action'], row['action'])
    return rows