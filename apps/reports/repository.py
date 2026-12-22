"""
All SQL for reports.

A report keeps a small snapshot of what was reported (its name and text) because the
thing can be deleted afterwards and the administrators still need to see what was said.
"""
from psycopg2 import errors as pg_errors

from apps.core.blocking import not_blocked
from apps.core.components import REPORT_EXCERPT, REPORT_LABEL
from apps.core.db import db_cursor
from apps.core.search import like_pattern

STATUS_FILTERS = ('open', 'resolved', 'dismissed', 'all')
KIND_FILTERS = ('all', 'user', 'post', 'comment', 'group', 'event')

_MEMBER = "EXISTS (SELECT 1 FROM user_group ug WHERE ug.group_id = {group} AND ug.userid = %(me)s)"

# What each kind of target looks like to the person reporting it. The WHERE part only lets
# them report what they are allowed to see themselves (posts and comments: group members only).
_TARGETS = {
    'user': """SELECT u.username AS label, u.bio AS excerpt, u.userid AS owner_id, u.username AS owner_name
               FROM users u
               WHERE u.userid = %(id)s AND NOT u.is_restricted
                 AND {NOT_BLOCKED}
                 AND (u.profile_visibility = 'everyone'
                      OR (SELECT is_admin FROM users WHERE userid = %(me)s)
                      OR EXISTS (SELECT 1 FROM friendship f
                                 WHERE f.user1_id = LEAST(%(me)s, u.userid) AND f.user2_id = GREATEST(%(me)s, u.userid)))""".replace('{NOT_BLOCKED}', not_blocked('u.userid')),
    'post': f"""SELECT 'Post by ' || u.username || ' in ' || g.group_name AS label, p.content AS excerpt,
                       u.userid AS owner_id, u.username AS owner_name
                FROM grouppost p JOIN grouptable g ON g.group_id = p.group_id JOIN users u ON u.userid = p.userid
                WHERE p.post_id = %(id)s AND {_MEMBER.format(group='p.group_id')}""",
    'comment': f"""SELECT 'Comment by ' || u.username || ' in ' || g.group_name AS label, c.content AS excerpt,
                          u.userid AS owner_id, u.username AS owner_name
                   FROM groupcomment c JOIN grouppost p ON p.post_id = c.post_id
                        JOIN grouptable g ON g.group_id = p.group_id JOIN users u ON u.userid = c.userid
                   WHERE c.comment_id = %(id)s AND {_MEMBER.format(group='p.group_id')}""",
    'group': f"""SELECT g.group_name AS label, g.description AS excerpt, u.userid AS owner_id,
                        COALESCE(u.username, '') AS owner_name
                 FROM grouptable g LEFT JOIN users u ON u.userid = g.created_by
                 WHERE g.group_id = %(id)s AND (NOT g.is_private OR {_MEMBER.format(group='g.group_id')})""",
    'event': f"""SELECT e.event_name AS label, e.event_description AS excerpt, u.userid AS owner_id,
                        u.username AS owner_name
                 FROM event e JOIN grouptable g ON g.group_id = e.group_id JOIN users u ON u.userid = e.creator_id
                 WHERE e.event_id = %(id)s AND (NOT g.is_private OR {_MEMBER.format(group='e.group_id')})""",
}

# Does the reported thing still exist? (used on the admin page)
_EXISTS = """CASE r.target_type
      WHEN 'user'    THEN EXISTS (SELECT 1 FROM users u WHERE u.userid = r.target_id)
      WHEN 'post'    THEN EXISTS (SELECT 1 FROM grouppost x WHERE x.post_id = r.target_id)
      WHEN 'comment' THEN EXISTS (SELECT 1 FROM groupcomment x WHERE x.comment_id = r.target_id)
      WHEN 'group'   THEN EXISTS (SELECT 1 FROM grouptable x WHERE x.group_id = r.target_id)
      WHEN 'event'   THEN EXISTS (SELECT 1 FROM event x WHERE x.event_id = r.target_id)
    END"""

_COLUMNS = """r.report_id, r.reporter_id, r.reporter_name, r.target_type, r.target_id, r.target_label,
    r.target_excerpt, r.reported_user_id, r.reported_name, r.reason, r.details, r.status, r.reviewed_name,
    r.admin_note, r.reviewed_at, r.created_at,
    (SELECT COUNT(*) FROM report x WHERE x.target_type = r.target_type AND x.target_id = r.target_id) AS target_reports"""


# --- The person reporting -----------------------------------------------------
def describe_target(kind, target_id, me):
    """What `me` is about to report, or None when it does not exist or they may not see it."""
    with db_cursor() as cur:
        cur.execute(_TARGETS[kind], {'id': target_id, 'me': me})
        row = cur.fetchone()
    if row is None:
        return None
    return {'label': (row['label'] or '')[:REPORT_LABEL], 'excerpt': (row['excerpt'] or '')[:REPORT_EXCERPT],
            'owner_id': row['owner_id'], 'owner_name': row['owner_name'] or ''}


def has_open_report(me, kind, target_id):
    with db_cursor() as cur:
        cur.execute("""SELECT 1 FROM report WHERE reporter_id = %s AND target_type = %s AND target_id = %s
                       AND status = 'open'""", (me, kind, target_id))
        return cur.fetchone() is not None


def create_report(me, reporter_name, kind, target_id, info, reason, details):
    """Store the report. Returns its id, or None when this person already has an open report on it."""
    try:
        with db_cursor(commit=True) as cur:
            cur.execute("""INSERT INTO report (reporter_id, reporter_name, target_type, target_id, target_label,
                                               target_excerpt, reported_user_id, reported_name, reason, details)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING report_id""",
                        (me, reporter_name[:50], kind, target_id, info['label'], info['excerpt'], info['owner_id'],
                         info['owner_name'][:50], reason, details))
            return cur.fetchone()['report_id']
    except pg_errors.UniqueViolation:
        return None


# --- Administrators -------------------------------------------------------------
def _where(q, status, kind):
    where, params = ['TRUE'], {}
    if status != 'all':
        where.append('r.status = %(status)s')
        params['status'] = status
    if kind != 'all':
        where.append('r.target_type = %(kind)s')
        params['kind'] = kind
    if q:
        where.append("""(r.reporter_name ILIKE %(q)s OR r.reported_name ILIKE %(q)s
                         OR r.target_label ILIKE %(q)s OR r.details ILIKE %(q)s)""")
        params['q'] = like_pattern(q)[0]
    return ' AND '.join(where), params


def count_reports(q, status, kind):
    where, params = _where(q, status, kind)
    with db_cursor() as cur:
        cur.execute(f'SELECT COUNT(*) AS n FROM report r WHERE {where}', params)
        return cur.fetchone()['n']


def list_reports(q, status, kind, limit, offset):
    """The open queue is oldest first (first come, first served); finished ones are newest first."""
    where, params = _where(q, status, kind)
    params.update(limit=limit, offset=offset)
    order = 'r.created_at, r.report_id' if status == 'open' else 'r.created_at DESC, r.report_id DESC'
    with db_cursor() as cur:
        cur.execute(f"""SELECT {_COLUMNS}, {_EXISTS} AS target_exists FROM report r WHERE {where}
                        ORDER BY {order} LIMIT %(limit)s OFFSET %(offset)s""", params)
        return cur.fetchall()


def get_report(report_id):
    with db_cursor() as cur:
        cur.execute(f"""SELECT {_COLUMNS}, {_EXISTS} AS target_exists,
                               (SELECT u.is_restricted FROM users u WHERE u.userid = r.reported_user_id) AS owner_restricted,
                               (SELECT u.is_admin FROM users u WHERE u.userid = r.reported_user_id) AS owner_is_admin
                        FROM report r WHERE r.report_id = %s""", (report_id,))
        return cur.fetchone()


def open_count():
    with db_cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM report WHERE status = 'open'")
        return cur.fetchone()['n']


def review_report(report_id, admin_id, admin_name, decision, note):
    """Close an open report ('resolved' or 'dismissed'). Returns the closed row, or None if it was not open."""
    with db_cursor(commit=True) as cur:
        cur.execute("""UPDATE report SET status = %s, reviewed_by = %s, reviewed_name = %s, admin_note = %s,
                              reviewed_at = NOW()
                       WHERE report_id = %s AND status = 'open'
                       RETURNING report_id, reporter_id, target_type, target_label""",
                    (decision, admin_id, admin_name[:50], note, report_id))
        return cur.fetchone()


def resolve_open_for_target(kind, target_id, admin_id, admin_name, note):
    """An admin acted on the thing itself (deleted it, restricted the person): close every open report on it."""
    with db_cursor(commit=True) as cur:
        cur.execute("""UPDATE report SET status = 'resolved', reviewed_by = %s, reviewed_name = %s, admin_note = %s,
                              reviewed_at = NOW()
                       WHERE target_type = %s AND target_id = %s AND status = 'open'
                       RETURNING report_id, reporter_id, target_type, target_label""",
                    (admin_id, admin_name[:50], note, kind, target_id))
        return cur.fetchall()