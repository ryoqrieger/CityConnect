"""All SQL for accounts lives here (views never write SQL)."""
from apps.core.db import db_cursor


def get_session_user(user_id):
    """User row + unread counts for the sidebar, or None."""
    with db_cursor() as cur:
        cur.execute("""
            SELECT u.userid, u.username, u.is_admin, u.is_restricted,
                   LEFT(md5(u.password), 12) AS pw_fp,
                   (SELECT COUNT(*) FROM message m
                     WHERE m.receiver_id = u.userid AND NOT m.is_read) AS unread_messages,
                   (SELECT COUNT(*) FROM notification n
                     WHERE n.recipient_id = u.userid AND NOT n.is_read) AS unread_notifications
            FROM users u
            WHERE u.userid = %s
        """, (user_id,))
        return cur.fetchone()


def get_user_for_login(username):
    """Look a user up by username (any letter case) for sign-in."""
    with db_cursor() as cur:
        cur.execute("""
            SELECT userid, username, password, is_admin, is_restricted,
                   LEFT(md5(password), 12) AS pw_fp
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
        cur.execute("""
            INSERT INTO users (username, email, gender, password, city_code, postal_code)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING userid, username, LEFT(md5(password), 12) AS pw_fp
        """, (username, email, gender, password_hash, city_code, postal_code))
        user = cur.fetchone()
        cur.executemany('INSERT INTO user_interest (userid, interest_id) VALUES (%s, %s)',
                        [(user['userid'], i) for i in interest_ids])
        return user


# --- Passwords ----------------------------------------------------------------
def get_user_by_email(email):
    with db_cursor() as cur:
        cur.execute("""SELECT userid, username, email, LEFT(md5(password), 12) AS pw_fp
                       FROM users WHERE LOWER(email) = LOWER(%s)""", (email,))
        return cur.fetchone()


def get_user_for_reset(user_id):
    with db_cursor() as cur:
        cur.execute("""SELECT userid, username, LEFT(md5(password), 12) AS pw_fp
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
        cur.execute("""UPDATE users SET password = %s WHERE userid = %s
                       RETURNING LEFT(md5(password), 12) AS pw_fp""", (password_hash, user_id))
        row = cur.fetchone()
        return row['pw_fp'] if row else None