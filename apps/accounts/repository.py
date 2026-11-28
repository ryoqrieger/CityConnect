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