"""All SQL for ratings. One rating per (rater, person rated); saving again edits it."""
from apps.core.blocking import is_blocked_between
from apps.core.db import db_cursor


def count_reviews(ratee_id):
    with db_cursor() as cur:
        cur.execute('SELECT COUNT(*) AS n FROM user_rating WHERE ratee_id = %s', (ratee_id,))
        return cur.fetchone()['n']


def list_reviews(ratee_id, limit, offset):
    with db_cursor() as cur:
        cur.execute("""SELECT r.rater_id, u.username, (u.avatar_data IS NOT NULL) AS has_avatar,
                              r.rating, r.comments, r.created_at
                       FROM user_rating r JOIN users u ON u.userid = r.rater_id
                       WHERE r.ratee_id = %s
                       ORDER BY r.created_at DESC, r.rater_id
                       LIMIT %s OFFSET %s""", (ratee_id, limit, offset))
        return cur.fetchall()


def get_my_rating(me, ratee_id):
    with db_cursor() as cur:
        cur.execute("""SELECT rating, comments, created_at FROM user_rating
                       WHERE rater_id = %s AND ratee_id = %s""", (me, ratee_id))
        return cur.fetchone()


def rating_blocker(me, ratee_id, now):
    """
    Why I may not rate this person, or None when I may:
    'missing', 'self', 'restricted', 'blocked', 'not_eligible'.
    Allowed: friends, and people I went to an event (that has already taken place) with.
    """
    if me == ratee_id:
        return 'self'
    with db_cursor() as cur:
        cur.execute('SELECT is_restricted FROM users WHERE userid = %s', (ratee_id,))
        row = cur.fetchone()
        if row is None:
            return 'missing'
        if row['is_restricted']:
            return 'restricted'
    if is_blocked_between(me, ratee_id):
        return 'blocked'
    with db_cursor() as cur:
        cur.execute("""
            SELECT EXISTS (SELECT 1 FROM friendship
                           WHERE user1_id = LEAST(%(me)s, %(them)s) AND user2_id = GREATEST(%(me)s, %(them)s))
                OR EXISTS (SELECT 1 FROM event_participation a
                           JOIN event_participation b ON b.event_id = a.event_id
                           JOIN event e ON e.event_id = a.event_id
                           WHERE a.userid = %(me)s AND b.userid = %(them)s
                             AND (e.event_date + e.event_time) < %(now)s) AS ok
        """, {'me': me, 'them': ratee_id, 'now': now})
        return None if cur.fetchone()['ok'] else 'not_eligible'


def save_rating(me, ratee_id, rating, comments):
    """Create or edit my rating. Returns 'created' or 'updated'."""
    with db_cursor(commit=True) as cur:
        cur.execute("""INSERT INTO user_rating (rater_id, ratee_id, rating, comments)
                       VALUES (%s, %s, %s, %s)
                       ON CONFLICT (rater_id, ratee_id)
                       DO UPDATE SET rating = EXCLUDED.rating, comments = EXCLUDED.comments, created_at = NOW()
                       RETURNING (xmax = 0) AS inserted""", (me, ratee_id, rating, comments))
        return 'created' if cur.fetchone()['inserted'] else 'updated'


def delete_rating(me, ratee_id):
    with db_cursor(commit=True) as cur:
        cur.execute('DELETE FROM user_rating WHERE rater_id = %s AND ratee_id = %s', (me, ratee_id))
        return cur.rowcount == 1