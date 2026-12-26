"""All SQL for accounts lives here (views never write SQL)."""
from apps.core.blocking import not_blocked
from apps.core.components import MUTUAL_NAMES_SHOWN
from apps.core.db import db_cursor


def pw_fp(prefix=''):
    """
    SQL for the session fingerprint: it changes when the password changes AND when the person uses
    "sign out everywhere" (session_epoch goes up). Epoch 0 gives exactly the plain password fingerprint,
    so existing sessions keep working when this is first deployed.
    """
    return (f"LEFT(md5({prefix}password || CASE WHEN {prefix}session_epoch = 0 THEN '' "
            f"ELSE ':' || {prefix}session_epoch END), 12)")


PW_FP = pw_fp()
PW_FP_USERS = pw_fp('u.')


def get_session_user(user_id):
    """User row + unread counts for the sidebar, or None."""
    with db_cursor() as cur:
        cur.execute(f"""
            SELECT u.userid, u.username, u.is_admin, u.is_restricted,
                   {PW_FP_USERS} AS pw_fp,
                   (SELECT COUNT(*) FROM mail m
                     WHERE m.receiver_id = u.userid AND NOT m.is_read
                       AND m.receiver_binned_at IS NULL AND NOT m.receiver_purged) AS unread_mail,
                   (SELECT COUNT(*) FROM notification n
                     WHERE n.recipient_id = u.userid AND NOT n.is_read) AS unread_notifications,
                   (SELECT COUNT(*) FROM friendrequest r
                     WHERE r.receiver_id = u.userid AND r.status = 'pending') AS pending_requests
            FROM users u
            WHERE u.userid = %s
        """, (user_id,))
        return cur.fetchone()


def get_user_for_login(username):
    """Look a user up by username (any letter case) for sign-in."""
    with db_cursor() as cur:
        cur.execute(f"""
            SELECT userid, username, password, is_admin, is_restricted,
                   {PW_FP} AS pw_fp
            FROM users
            WHERE LOWER(username) = LOWER(%s)
        """, (username,))
        return cur.fetchone()


def get_dashboard_data(user_id):
    """Profile summary and counts for the dashboard."""
    with db_cursor() as cur:
        cur.execute("""
            SELECT u.username, c.city_name, n.area_name,
                   (SELECT COUNT(*) FROM friendship f
                     WHERE u.userid IN (f.user1_id, f.user2_id)) AS friends,
                   (SELECT COUNT(*) FROM friendrequest r
                     WHERE r.receiver_id = u.userid AND r.status = 'pending') AS pending_requests,
                   (SELECT COUNT(*) FROM user_group g WHERE g.userid = u.userid) AS groups,
                   (SELECT COUNT(*) FROM user_interest i WHERE i.userid = u.userid) AS interests
            FROM users u
            LEFT JOIN city c ON c.city_code = u.city_code
            LEFT JOIN neighborhood n ON n.postal_code = u.postal_code
            WHERE u.userid = %s
        """, (user_id,))
        return cur.fetchone()


# --- Signup -----------------------------------------------------------------
def get_cities():
    with db_cursor() as cur:
        cur.execute('SELECT city_code, city_name FROM city ORDER BY city_name')
        return cur.fetchall()


def get_neighborhoods(city_code):
    with db_cursor() as cur:
        cur.execute("""SELECT postal_code, area_name FROM neighborhood
                       WHERE city_code = %s ORDER BY area_name""", (city_code,))
        return cur.fetchall()


def get_interests():
    with db_cursor() as cur:
        cur.execute('SELECT interest_id, interest_name FROM interest ORDER BY interest_name')
        return cur.fetchall()


def username_exists(username):
    with db_cursor() as cur:
        cur.execute('SELECT 1 FROM users WHERE LOWER(username) = LOWER(%s)', (username,))
        return cur.fetchone() is not None


def email_exists(email):
    with db_cursor() as cur:
        cur.execute('SELECT 1 FROM users WHERE LOWER(email) = LOWER(%s)', (email,))
        return cur.fetchone() is not None


def create_user(username, email, gender, password_hash, city_code, postal_code, interest_ids):
    """
    Insert the user and their interests in ONE transaction.
    Raises psycopg2.errors.UniqueViolation if the username/email was taken meanwhile.
    """
    with db_cursor(commit=True) as cur:
        cur.execute(f"""
            INSERT INTO users (username, email, gender, password, city_code, postal_code)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING userid, username, {PW_FP} AS pw_fp
        """, (username, email, gender, password_hash, city_code, postal_code))
        user = cur.fetchone()
        cur.executemany('INSERT INTO user_interest (userid, interest_id) VALUES (%s, %s)',
                        [(user['userid'], i) for i in interest_ids])
        return user


# --- Passwords ----------------------------------------------------------------
def get_user_by_email(email):
    with db_cursor() as cur:
        cur.execute(f"""SELECT userid, username, email, {PW_FP} AS pw_fp
                       FROM users WHERE LOWER(email) = LOWER(%s)""", (email,))
        return cur.fetchone()


def get_user_for_reset(user_id):
    with db_cursor() as cur:
        cur.execute(f"""SELECT userid, username, {PW_FP} AS pw_fp
                       FROM users WHERE userid = %s""", (user_id,))
        return cur.fetchone()


def get_password_hash(user_id):
    with db_cursor() as cur:
        cur.execute('SELECT password FROM users WHERE userid = %s', (user_id,))
        row = cur.fetchone()
        return row['password'] if row else None


def update_password(user_id, password_hash):
    """Save the new hash; returns the new session fingerprint."""
    with db_cursor(commit=True) as cur:
        cur.execute(f"""UPDATE users SET password = %s WHERE userid = %s
                       RETURNING {PW_FP} AS pw_fp""", (password_hash, user_id))
        row = cur.fetchone()
        return row['pw_fp'] if row else None


# --- Profiles -----------------------------------------------------------------
def get_profile(user_id):
    """Everything shown on a profile page (never the email or password)."""
    with db_cursor() as cur:
        cur.execute("""
            SELECT u.userid, u.username, u.gender, u.bio, u.created_at, u.is_restricted,
                   u.profile_visibility, u.mail_from,
                   (u.avatar_data IS NOT NULL) AS has_avatar,
                   c.city_name, n.area_name,
                   (SELECT ROUND(AVG(r.rating), 1) FROM user_rating r WHERE r.ratee_id = u.userid) AS avg_rating,
                   (SELECT COUNT(*) FROM user_rating r WHERE r.ratee_id = u.userid) AS rating_count,
                   (SELECT COUNT(*) FROM friendship f WHERE u.userid IN (f.user1_id, f.user2_id)) AS friend_count
            FROM users u
            LEFT JOIN city c ON c.city_code = u.city_code
            LEFT JOIN neighborhood n ON n.postal_code = u.postal_code
            WHERE u.userid = %s
        """, (user_id,))
        return cur.fetchone()


def get_interest_names(user_id):
    with db_cursor() as cur:
        cur.execute("""SELECT i.interest_name FROM user_interest ui
                       JOIN interest i ON i.interest_id = ui.interest_id
                       WHERE ui.userid = %s ORDER BY i.interest_name""", (user_id,))
        return [r['interest_name'] for r in cur.fetchall()]


def get_shared_interest_names(user_id, other_id):
    with db_cursor() as cur:
        cur.execute("""SELECT i.interest_name FROM user_interest a
                       JOIN user_interest b ON b.interest_id = a.interest_id AND b.userid = %s
                       JOIN interest i ON i.interest_id = a.interest_id
                       WHERE a.userid = %s ORDER BY i.interest_name""", (other_id, user_id))
        return [r['interest_name'] for r in cur.fetchall()]


def get_profile_for_edit(user_id):
    with db_cursor() as cur:
        cur.execute("""SELECT bio, gender, city_code, postal_code, (avatar_data IS NOT NULL) AS has_avatar
                       FROM users WHERE userid = %s""", (user_id,))
        row = cur.fetchone()
        cur.execute('SELECT interest_id FROM user_interest WHERE userid = %s', (user_id,))
        row['interest_ids'] = [r['interest_id'] for r in cur.fetchall()]
        return row


def update_profile(user_id, bio, gender, city_code, postal_code, interest_ids, avatar=None):
    """
    Save the profile and replace the interest list in ONE transaction.
    `avatar` is (bytes, mime) to replace the photo, or None to keep the current one.
    """
    with db_cursor(commit=True) as cur:
        cur.execute("""UPDATE users SET bio = %s, gender = %s, city_code = %s, postal_code = %s
                       WHERE userid = %s""", (bio, gender, city_code, postal_code, user_id))
        if avatar is not None:
            cur.execute('UPDATE users SET avatar_data = %s, avatar_mime = %s WHERE userid = %s',
                        (avatar[0], avatar[1], user_id))
        cur.execute('DELETE FROM user_interest WHERE userid = %s', (user_id,))
        cur.executemany('INSERT INTO user_interest (userid, interest_id) VALUES (%s, %s)',
                        [(user_id, i) for i in interest_ids])


def remove_avatar(user_id):
    with db_cursor(commit=True) as cur:
        cur.execute('UPDATE users SET avatar_data = NULL, avatar_mime = NULL WHERE userid = %s', (user_id,))


def get_avatar_etag(user_id):
    """(etag, mime) of the stored photo, or None when there is none."""
    with db_cursor() as cur:
        cur.execute("""SELECT md5(avatar_data) AS etag, avatar_mime FROM users
                       WHERE userid = %s AND avatar_data IS NOT NULL""", (user_id,))
        row = cur.fetchone()
        return (row['etag'], row['avatar_mime']) if row else None


def get_avatar_data(user_id):
    with db_cursor() as cur:
        cur.execute('SELECT avatar_data FROM users WHERE userid = %s', (user_id,))
        row = cur.fetchone()
        return bytes(row['avatar_data']) if row and row['avatar_data'] else None


# --- Finding people -----------------------------------------------------------
# `condition` is a fixed SQL fragment supplied by a MatchStrategy (never user input);
# every value still goes through %s parameters.
_MATCH_BASE = """
    FROM users u
    JOIN user_interest ui ON ui.userid = u.userid
    JOIN user_interest mine ON mine.interest_id = ui.interest_id AND mine.userid = %(me)s
    JOIN interest i ON i.interest_id = ui.interest_id
    WHERE u.userid <> %(me)s
      AND NOT u.is_restricted
      AND u.searchable
      AND {not_blocked}
      AND {condition}
      AND NOT EXISTS (SELECT 1 FROM friendship f
                      WHERE f.user1_id = LEAST(u.userid, %(me)s) AND f.user2_id = GREATEST(u.userid, %(me)s))
"""


def get_location(user_id):
    with db_cursor() as cur:
        cur.execute("""SELECT u.city_code, u.postal_code, c.city_name, n.area_name
                       FROM users u
                       LEFT JOIN city c ON c.city_code = u.city_code
                       LEFT JOIN neighborhood n ON n.postal_code = u.postal_code
                       WHERE u.userid = %s""", (user_id,))
        return cur.fetchone()


def count_matches(user_id, condition, param):
    sql = 'SELECT COUNT(DISTINCT u.userid) AS n ' + _MATCH_BASE.format(condition=condition.replace('%s', '%(loc)s'), not_blocked=not_blocked('u.userid'))
    with db_cursor() as cur:
        cur.execute(sql, {'me': user_id, 'loc': param})
        return cur.fetchone()['n']


def find_matches(user_id, condition, param, limit, offset):
    """People who share at least one interest, most shared first, then by name."""
    sql = """
        SELECT u.userid, u.username, (u.avatar_data IS NOT NULL) AS has_avatar,
               COUNT(*) AS shared,
               ARRAY_AGG(i.interest_name ORDER BY i.interest_name) AS shared_names,
               (SELECT c.city_name FROM city c WHERE c.city_code = u.city_code) AS city_name,
               (SELECT n.area_name FROM neighborhood n WHERE n.postal_code = u.postal_code) AS area_name,
               (SELECT CASE WHEN r.sender_id = %(me)s THEN 'sent' ELSE 'received' END
                  FROM friendrequest r
                 WHERE r.status = 'pending'
                   AND LEAST(r.sender_id, r.receiver_id) = LEAST(u.userid, %(me)s)
                   AND GREATEST(r.sender_id, r.receiver_id) = GREATEST(u.userid, %(me)s)) AS request_state
    """ + _MATCH_BASE.format(condition=condition.replace('%s', '%(loc)s'), not_blocked=not_blocked('u.userid')) + """
        GROUP BY u.userid
        ORDER BY shared DESC, LOWER(u.username), u.userid
        LIMIT %(limit)s OFFSET %(offset)s
    """
    with db_cursor() as cur:
        cur.execute(sql, {'me': user_id, 'loc': param, 'limit': limit, 'offset': offset})
        return cur.fetchall()


# --- Mutual friends ------------------------------------------------------------
# `mine` is my friends (collected once). Restricted friends do not count as a connection.
_MY_FRIENDS = """
    mine AS (SELECT f.user2_id AS fid FROM friendship f WHERE f.user1_id = %(me)s
             UNION ALL SELECT f.user1_id FROM friendship f WHERE f.user2_id = %(me)s)
"""
# Every (friend of a friend, the friend who connects us) pair.
_CANDIDATES = """
    WITH """ + _MY_FRIENDS + """,
    via AS (SELECT m.fid FROM mine m JOIN users fu ON fu.userid = m.fid WHERE NOT fu.is_restricted),
    links AS (SELECT f.user2_id AS cid, v.fid FROM via v JOIN friendship f ON f.user1_id = v.fid
              UNION ALL SELECT f.user1_id, v.fid FROM via v JOIN friendship f ON f.user2_id = v.fid),
    ranked AS (SELECT l.cid, COUNT(*) AS mutual FROM links l
               WHERE l.cid <> %(me)s AND l.cid NOT IN (SELECT fid FROM mine) AND {not_blocked}
               GROUP BY l.cid)
"""
_SUGGESTABLE = 'FROM ranked r JOIN users u ON u.userid = r.cid AND NOT u.is_restricted AND u.searchable'


def _candidates():
    return _CANDIDATES.replace('{not_blocked}', not_blocked('l.cid'))


def count_suggestions(user_id):
    with db_cursor() as cur:
        cur.execute(f'{_candidates()} SELECT COUNT(*) AS n {_SUGGESTABLE}', {'me': user_id})
        return cur.fetchone()['n']


def find_suggestions(user_id, limit, offset):
    """
    People who share a friend with me, most mutual friends first. For a friends-only profile the row
    carries only the name and photo (`hidden` is true): no area, interests, count or names.
    """
    sql = f"""{_candidates()},
        page AS (SELECT u.userid, u.username, (u.avatar_data IS NOT NULL) AS has_avatar, r.mutual,
                        u.profile_visibility = 'friends' AS hidden, u.city_code, u.postal_code
                 {_SUGGESTABLE}
                 ORDER BY r.mutual DESC, LOWER(u.username), u.userid LIMIT %(limit)s OFFSET %(offset)s)
        SELECT p.userid, p.username, p.has_avatar, p.hidden,
               CASE WHEN p.hidden THEN NULL ELSE p.mutual END AS mutual,
               CASE WHEN p.hidden THEN NULL ELSE ARRAY(
                    SELECT fu.username FROM links l JOIN users fu ON fu.userid = l.fid
                    WHERE l.cid = p.userid ORDER BY LOWER(fu.username) LIMIT %(names)s) END AS mutual_names,
               CASE WHEN p.hidden THEN NULL ELSE ARRAY(
                    SELECT i.interest_name FROM user_interest a
                    JOIN user_interest b ON b.interest_id = a.interest_id AND b.userid = %(me)s
                    JOIN interest i ON i.interest_id = a.interest_id
                    WHERE a.userid = p.userid ORDER BY i.interest_name) END AS shared_names,
               CASE WHEN p.hidden THEN NULL
                    ELSE (SELECT c.city_name FROM city c WHERE c.city_code = p.city_code) END AS city_name,
               CASE WHEN p.hidden THEN NULL
                    ELSE (SELECT n.area_name FROM neighborhood n WHERE n.postal_code = p.postal_code) END AS area_name,
               (SELECT CASE WHEN q.sender_id = %(me)s THEN 'sent' ELSE 'received' END FROM friendrequest q
                 WHERE q.status = 'pending'
                   AND LEAST(q.sender_id, q.receiver_id) = LEAST(p.userid, %(me)s)
                   AND GREATEST(q.sender_id, q.receiver_id) = GREATEST(p.userid, %(me)s)) AS request_state
        FROM page p ORDER BY p.mutual DESC, LOWER(p.username), p.userid"""
    with db_cursor() as cur:
        cur.execute(sql, {'me': user_id, 'limit': limit, 'offset': offset, 'names': MUTUAL_NAMES_SHOWN})
        return cur.fetchall()


def mutual_friends(user_id, other_id):
    """(how many friends the two have in common, the first few names)."""
    with db_cursor() as cur:
        cur.execute("""WITH """ + _MY_FRIENDS + """,
                       theirs AS (SELECT f.user2_id AS fid FROM friendship f WHERE f.user1_id = %(other)s
                                  UNION ALL SELECT f.user1_id FROM friendship f WHERE f.user2_id = %(other)s),
                       both_sides AS (SELECT u.username FROM mine m
                                      JOIN theirs t ON t.fid = m.fid
                                      JOIN users u ON u.userid = m.fid AND NOT u.is_restricted)
                       SELECT (SELECT COUNT(*) FROM both_sides) AS n,
                              ARRAY(SELECT username FROM both_sides ORDER BY LOWER(username) LIMIT %(names)s) AS names""",
                    {'me': user_id, 'other': other_id, 'names': MUTUAL_NAMES_SHOWN})
        row = cur.fetchone()
        return row['n'], row['names']


# --- Privacy settings ---------------------------------------------------------
def get_privacy(user_id):
    with db_cursor() as cur:
        cur.execute('SELECT profile_visibility, mail_from, searchable FROM users WHERE userid = %s', (user_id,))
        return cur.fetchone()


def update_privacy(user_id, profile_visibility, mail_from, searchable):
    with db_cursor(commit=True) as cur:
        cur.execute("""UPDATE users SET profile_visibility = %s, mail_from = %s, searchable = %s
                       WHERE userid = %s""", (profile_visibility, mail_from, searchable, user_id))