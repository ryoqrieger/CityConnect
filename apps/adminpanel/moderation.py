"""
SQL for admin moderation: list, look up and delete groups, events, posts, comments and ratings.

Every delete returns what was removed (or None when it was already gone) so the view can
tell the owner. Deleting a group, event or post removes what hangs under it (foreign keys cascade).
"""
from apps.core.components import ADMIN_EXCERPT
from apps.core.db import db_cursor
from apps.core.search import like_pattern

FILTERS = {
    'groups': ('all', 'public', 'private'),
    'events': ('upcoming', 'past', 'all'),
    'posts': (),
    'comments': (),
    'ratings': ('all', 'low', 'commented'),
}


def _run(sql, params, one=False):
    with db_cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone() if one else cur.fetchall()


# --- Groups -------------------------------------------------------------------
def _groups_where(q, flt):
    where, params = ['TRUE'], {}
    if q:
        where.append('g.group_name ILIKE %(q)s')
        params['q'] = like_pattern(q)[0]
    if flt == 'public':
        where.append('NOT g.is_private')
    elif flt == 'private':
        where.append('g.is_private')
    return ' AND '.join(where), params


def count_groups(q, flt, now):
    where, params = _groups_where(q, flt)
    return _run(f'SELECT COUNT(*) AS n FROM grouptable g WHERE {where}', params, one=True)['n']


def list_groups(q, flt, now, limit, offset):
    where, params = _groups_where(q, flt)
    params.update(limit=limit, offset=offset)
    return _run(f"""
        SELECT g.group_id, g.group_name, g.is_private, g.created_at, u.username AS creator,
               (SELECT COUNT(*) FROM user_group ug WHERE ug.group_id = g.group_id) AS members,
               (SELECT COUNT(*) FROM grouppost p WHERE p.group_id = g.group_id)    AS posts,
               (SELECT COUNT(*) FROM event e WHERE e.group_id = g.group_id)        AS events
        FROM grouptable g LEFT JOIN users u ON u.userid = g.created_by
        WHERE {where}
        ORDER BY g.created_at DESC, g.group_id DESC
        LIMIT %(limit)s OFFSET %(offset)s""", params)


def get_group(group_id):
    return _run("""SELECT g.group_id, g.group_name, g.is_private,
                          (SELECT COUNT(*) FROM user_group ug WHERE ug.group_id = g.group_id) AS members,
                          (SELECT COUNT(*) FROM grouppost p WHERE p.group_id = g.group_id)    AS posts,
                          (SELECT COUNT(*) FROM event e WHERE e.group_id = g.group_id)        AS events
                   FROM grouptable g WHERE g.group_id = %s""", (group_id,), one=True)


def delete_group(group_id):
    """Delete the group; returns {'label', 'owner_ids'} (the group's admins and creator) or None."""
    with db_cursor(commit=True) as cur:
        cur.execute('SELECT group_name, created_by FROM grouptable WHERE group_id = %s FOR UPDATE', (group_id,))
        group = cur.fetchone()
        if group is None:
            return None
        cur.execute("SELECT userid FROM user_group WHERE group_id = %s AND role = 'admin'", (group_id,))
        owners = {r['userid'] for r in cur.fetchall()}
        if group['created_by']:
            owners.add(group['created_by'])
        cur.execute('DELETE FROM grouptable WHERE group_id = %s', (group_id,))
        return {'label': group['group_name'], 'owner_ids': sorted(owners)}


# --- Events -------------------------------------------------------------------
def _events_where(q, flt, now):
    where, params = ['TRUE'], {'now': now}
    if q:
        where.append('e.event_name ILIKE %(q)s')
        params['q'] = like_pattern(q)[0]
    if flt == 'upcoming':
        where.append('(e.event_date + e.event_time) >= %(now)s')
    elif flt == 'past':
        where.append('(e.event_date + e.event_time) < %(now)s')
    return ' AND '.join(where), params


def count_events(q, flt, now):
    where, params = _events_where(q, flt, now)
    return _run(f'SELECT COUNT(*) AS n FROM event e WHERE {where}', params, one=True)['n']


def list_events(q, flt, now, limit, offset):
    where, params = _events_where(q, flt, now)
    params.update(limit=limit, offset=offset)
    order = 'e.event_date DESC, e.event_time DESC' if flt == 'past' else 'e.event_date, e.event_time'
    return _run(f"""
        SELECT e.event_id, e.event_name, e.event_date, e.event_time, e.capacity,
               g.group_id, g.group_name, u.username AS creator,
               (SELECT COUNT(*) FROM event_participation ep WHERE ep.event_id = e.event_id) AS going
        FROM event e JOIN grouptable g ON g.group_id = e.group_id
                     JOIN users u ON u.userid = e.creator_id
        WHERE {where}
        ORDER BY {order}, e.event_id
        LIMIT %(limit)s OFFSET %(offset)s""", params)


def get_event(event_id):
    return _run("""SELECT e.event_id, e.event_name, e.event_date, e.event_time, g.group_name,
                          (SELECT COUNT(*) FROM event_participation ep WHERE ep.event_id = e.event_id) AS going
                   FROM event e JOIN grouptable g ON g.group_id = e.group_id
                   WHERE e.event_id = %s""", (event_id,), one=True)


def delete_event(event_id):
    row = _delete_returning('DELETE FROM event WHERE event_id = %s RETURNING event_name, creator_id', (event_id,))
    return None if row is None else {'label': row['event_name'], 'owner_ids': [row['creator_id']]}


# --- Posts --------------------------------------------------------------------
def _posts_where(q):
    if not q:
        return 'TRUE', {}
    return '(p.content ILIKE %(q)s OR u.username ILIKE %(q)s)', {'q': like_pattern(q)[0]}


def count_posts(q, flt, now):
    where, params = _posts_where(q)
    return _run(f'SELECT COUNT(*) AS n FROM grouppost p JOIN users u ON u.userid = p.userid WHERE {where}',
                params, one=True)['n']


def list_posts(q, flt, now, limit, offset):
    where, params = _posts_where(q)
    params.update(limit=limit, offset=offset, n=ADMIN_EXCERPT)
    return _run(f"""
        SELECT p.post_id, LEFT(p.content, %(n)s) AS excerpt, (LENGTH(p.content) > %(n)s) AS cut, p.post_time,
               u.userid, u.username, (u.avatar_data IS NOT NULL) AS has_avatar,
               g.group_id, g.group_name,
               (SELECT COUNT(*) FROM groupcomment c WHERE c.post_id = p.post_id) AS comments
        FROM grouppost p JOIN users u ON u.userid = p.userid JOIN grouptable g ON g.group_id = p.group_id
        WHERE {where}
        ORDER BY p.post_time DESC, p.post_id DESC
        LIMIT %(limit)s OFFSET %(offset)s""", params)


def get_post(post_id):
    return _run("""SELECT p.post_id, p.content, p.post_time, u.username, g.group_name,
                          (SELECT COUNT(*) FROM groupcomment c WHERE c.post_id = p.post_id) AS comments
                   FROM grouppost p JOIN users u ON u.userid = p.userid JOIN grouptable g ON g.group_id = p.group_id
                   WHERE p.post_id = %s""", (post_id,), one=True)


def delete_post(post_id):
    row = _delete_returning("""
        WITH d AS (DELETE FROM grouppost WHERE post_id = %s RETURNING userid, group_id)
        SELECT d.userid, d.group_id, g.group_name FROM d JOIN grouptable g ON g.group_id = d.group_id""",
                            (post_id,))
    return None if row is None else {'label': row['group_name'], 'owner_ids': [row['userid']],
                                     'group_id': row['group_id']}


# --- Comments -----------------------------------------------------------------
def _comments_where(q):
    if not q:
        return 'TRUE', {}
    return '(c.content ILIKE %(q)s OR u.username ILIKE %(q)s)', {'q': like_pattern(q)[0]}


def count_comments(q, flt, now):
    where, params = _comments_where(q)
    return _run(f'SELECT COUNT(*) AS n FROM groupcomment c JOIN users u ON u.userid = c.userid WHERE {where}',
                params, one=True)['n']


def list_comments(q, flt, now, limit, offset):
    where, params = _comments_where(q)
    params.update(limit=limit, offset=offset, n=ADMIN_EXCERPT)
    return _run(f"""
        SELECT c.comment_id, LEFT(c.content, %(n)s) AS excerpt, (LENGTH(c.content) > %(n)s) AS cut, c.comment_time,
               u.userid, u.username, (u.avatar_data IS NOT NULL) AS has_avatar,
               g.group_id, g.group_name
        FROM groupcomment c JOIN users u ON u.userid = c.userid
                            JOIN grouppost p ON p.post_id = c.post_id
                            JOIN grouptable g ON g.group_id = p.group_id
        WHERE {where}
        ORDER BY c.comment_time DESC, c.comment_id DESC
        LIMIT %(limit)s OFFSET %(offset)s""", params)


def get_comment(comment_id):
    return _run("""SELECT c.comment_id, c.content, c.comment_time, u.username, g.group_name
                   FROM groupcomment c JOIN users u ON u.userid = c.userid
                        JOIN grouppost p ON p.post_id = c.post_id
                        JOIN grouptable g ON g.group_id = p.group_id
                   WHERE c.comment_id = %s""", (comment_id,), one=True)


def delete_comment(comment_id):
    row = _delete_returning("""
        WITH d AS (DELETE FROM groupcomment WHERE comment_id = %s RETURNING userid, post_id)
        SELECT d.userid, p.group_id, g.group_name
        FROM d JOIN grouppost p ON p.post_id = d.post_id JOIN grouptable g ON g.group_id = p.group_id""",
                            (comment_id,))
    return None if row is None else {'label': row['group_name'], 'owner_ids': [row['userid']],
                                     'group_id': row['group_id']}


# --- Ratings ------------------------------------------------------------------
def _ratings_where(q, flt):
    where, params = ['TRUE'], {}
    if q:
        where.append('(r1.username ILIKE %(q)s OR r2.username ILIKE %(q)s OR r.comments ILIKE %(q)s)')
        params['q'] = like_pattern(q)[0]
    if flt == 'low':
        where.append('r.rating <= 2')
    elif flt == 'commented':
        where.append("BTRIM(r.comments) <> ''")
    return ' AND '.join(where), params


_RATING_FROM = """FROM user_rating r JOIN users r1 ON r1.userid = r.rater_id
                                      JOIN users r2 ON r2.userid = r.ratee_id"""


def count_ratings(q, flt, now):
    where, params = _ratings_where(q, flt)
    return _run(f'SELECT COUNT(*) AS n {_RATING_FROM} WHERE {where}', params, one=True)['n']


def list_ratings(q, flt, now, limit, offset):
    where, params = _ratings_where(q, flt)
    params.update(limit=limit, offset=offset, n=ADMIN_EXCERPT)
    return _run(f"""
        SELECT r.rater_id, r.ratee_id, r.rating, LEFT(r.comments, %(n)s) AS excerpt,
               (LENGTH(r.comments) > %(n)s) AS cut, r.created_at,
               r1.username AS rater, r2.username AS ratee
        {_RATING_FROM}
        WHERE {where}
        ORDER BY r.created_at DESC, r.rater_id, r.ratee_id
        LIMIT %(limit)s OFFSET %(offset)s""", params)


def get_rating(rater_id, ratee_id):
    return _run(f"""SELECT r.rater_id, r.ratee_id, r.rating, r.comments, r.created_at,
                           r1.username AS rater, r2.username AS ratee
                    {_RATING_FROM} WHERE r.rater_id = %s AND r.ratee_id = %s""", (rater_id, ratee_id), one=True)


def delete_rating(rater_id, ratee_id):
    row = _delete_returning("""
        WITH d AS (DELETE FROM user_rating WHERE rater_id = %s AND ratee_id = %s RETURNING rater_id, ratee_id)
        SELECT d.rater_id, d.ratee_id, u.username AS ratee FROM d JOIN users u ON u.userid = d.ratee_id""",
                            (rater_id, ratee_id))
    return None if row is None else {'label': row['ratee'], 'owner_ids': [row['rater_id']],
                                     'ratee_id': row['ratee_id']}


def _delete_returning(sql, params):
    with db_cursor(commit=True) as cur:
        cur.execute(sql, params)
        return cur.fetchone()


# one place that maps a list name to its functions
LISTERS = {
    'groups': (count_groups, list_groups),
    'events': (count_events, list_events),
    'posts': (count_posts, list_posts),
    'comments': (count_comments, list_comments),
    'ratings': (count_ratings, list_ratings),
}