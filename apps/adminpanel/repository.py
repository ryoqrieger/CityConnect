"""All SQL for the admin panel lives here (views never write SQL)."""
from django.conf import settings

from apps.core.components import ADMIN_CHART_DAYS, ADMIN_NEW_DAYS
from apps.core.db import db_cursor
from apps.core.search import like_pattern

USER_FILTERS = ('all', 'admins', 'restricted', 'new')


def get_stats(today):
    """Numbers for the dashboard cards. `today` is the site-local date."""
    with db_cursor() as cur:
        cur.execute("""
            SELECT
              (SELECT COUNT(*) FROM users)                          AS users,
              (SELECT COUNT(*) FROM users WHERE is_admin)           AS admins,
              (SELECT COUNT(*) FROM users WHERE is_restricted)      AS restricted,
              (SELECT COUNT(*) FROM users
                WHERE created_at >= (%(today)s::date - %(days)s + 1)::timestamp AT TIME ZONE %(tz)s) AS new_users,
              (SELECT COUNT(*) FROM grouptable)                     AS groups,
              (SELECT COUNT(*) FROM event)                          AS events,
              (SELECT COUNT(*) FROM event WHERE event_date >= %(today)s) AS upcoming_events,
              (SELECT COUNT(*) FROM grouppost)                      AS posts,
              (SELECT COUNT(*) FROM groupcomment)                   AS comments,
              (SELECT COUNT(*) FROM mail)                           AS mail,
              (SELECT COUNT(*) FROM user_rating)                    AS ratings,
              (SELECT COUNT(*) FROM friendship)                     AS friendships,
              (SELECT COUNT(*) FROM report WHERE status = 'open')   AS open_reports
        """, {'tz': settings.TIME_ZONE, 'today': today, 'days': ADMIN_NEW_DAYS})
        return cur.fetchone()


def daily_activity(today):
    """One row per day for the last ADMIN_CHART_DAYS days (oldest first), zero-filled, with the
    number of sign-ups, mails, events and reports created on that day (site time zone)."""
    with db_cursor() as cur:
        cur.execute("""
            WITH days AS (
                SELECT d::date AS day
                FROM generate_series(%(today)s::date - (%(days)s - 1), %(today)s::date, '1 day') AS d
            ),
            span AS (SELECT MIN(day)::timestamp AT TIME ZONE %(tz)s AS start FROM days),
            u AS (SELECT (created_at AT TIME ZONE %(tz)s)::date AS day, COUNT(*) AS n
                    FROM users, span WHERE created_at >= span.start GROUP BY 1),
            m AS (SELECT (sent_at AT TIME ZONE %(tz)s)::date AS day, COUNT(*) AS n
                    FROM mail, span WHERE sent_at >= span.start GROUP BY 1),
            e AS (SELECT (created_at AT TIME ZONE %(tz)s)::date AS day, COUNT(*) AS n
                    FROM event, span WHERE created_at >= span.start GROUP BY 1),
            r AS (SELECT (created_at AT TIME ZONE %(tz)s)::date AS day, COUNT(*) AS n
                    FROM report, span WHERE created_at >= span.start GROUP BY 1)
            SELECT days.day,
                   COALESCE(u.n, 0) AS signups, COALESCE(m.n, 0) AS mails,
                   COALESCE(e.n, 0) AS events,  COALESCE(r.n, 0) AS reports
            FROM days
            LEFT JOIN u USING (day) LEFT JOIN m USING (day)
            LEFT JOIN e USING (day) LEFT JOIN r USING (day)
            ORDER BY days.day
        """, {'tz': settings.TIME_ZONE, 'today': today, 'days': ADMIN_CHART_DAYS})
        return cur.fetchall()


# --- Users ------------------------------------------------------------------
def _user_where(q, flt, today):
    where, params = ['TRUE'], {'tz': settings.TIME_ZONE, 'today': today, 'days': ADMIN_NEW_DAYS}
    if q:
        contains, _ = like_pattern(q)
        where.append("(u.username ILIKE %(q)s OR u.email ILIKE %(q)s)")
        params['q'] = contains
    if flt == 'admins':
        where.append('u.is_admin')
    elif flt == 'restricted':
        where.append('u.is_restricted')
    elif flt == 'new':
        where.append("u.created_at >= (%(today)s::date - %(days)s + 1)::timestamp AT TIME ZONE %(tz)s")
    return ' AND '.join(where), params


def count_users(q, flt, today):
    where, params = _user_where(q, flt, today)
    with db_cursor() as cur:
        cur.execute(f'SELECT COUNT(*) AS n FROM users u WHERE {where}', params)
        return cur.fetchone()['n']


def list_users(q, flt, today, limit, offset):
    where, params = _user_where(q, flt, today)
    params.update(limit=limit, offset=offset)
    with db_cursor() as cur:
        cur.execute(f"""
            SELECT u.userid, u.username, u.email, u.is_admin, u.is_restricted, u.created_at,
                   (u.avatar_data IS NOT NULL) AS has_avatar, c.city_name
            FROM users u
            LEFT JOIN city c ON c.city_code = u.city_code
            WHERE {where}
            ORDER BY u.created_at DESC, u.userid DESC
            LIMIT %(limit)s OFFSET %(offset)s
        """, params)
        return cur.fetchall()


def get_user(user_id):
    with db_cursor() as cur:
        cur.execute("""SELECT userid, username, email, is_admin, is_restricted,
                              (avatar_data IS NOT NULL) AS has_avatar
                       FROM users WHERE userid = %s""", (user_id,))
        return cur.fetchone()


# action -> (column, new value)
USER_ACTIONS = {
    'restrict': ('is_restricted', True),
    'unrestrict': ('is_restricted', False),
    'make-admin': ('is_admin', True),
    'remove-admin': ('is_admin', False),
}


def apply_user_action(actor_id, target_id, action):
    """
    Restrict / unrestrict / promote / demote one user. Returns an outcome word:
    'done', 'unchanged', 'missing', 'self', 'is_admin' (cannot restrict an admin),
    'restricted' (cannot promote a restricted user) or 'last_admin'.
    """
    column, value = USER_ACTIONS[action]
    if actor_id == target_id:
        return 'self'
    with db_cursor(commit=True) as cur:
        # Lock every admin row first, so two admins cannot demote each other at the same moment.
        cur.execute('SELECT userid FROM users WHERE is_admin ORDER BY userid FOR UPDATE')
        admin_ids = {r['userid'] for r in cur.fetchall()}
        cur.execute('SELECT userid, is_admin, is_restricted FROM users WHERE userid = %s FOR UPDATE',
                    (target_id,))
        target = cur.fetchone()
        if target is None:
            return 'missing'
        if target[column] == value:
            return 'unchanged'
        if action == 'restrict' and target['is_admin']:
            return 'is_admin'
        if action == 'make-admin' and target['is_restricted']:
            return 'restricted'
        if action == 'remove-admin' and admin_ids <= {target_id}:
            return 'last_admin'
        cur.execute(f'UPDATE users SET {column} = %s WHERE userid = %s', (value, target_id))
        return 'done'