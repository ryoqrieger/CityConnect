"""All SQL for mail. Every person has their own copy of the folders: Inbox and Sent hide
mail that person has moved to the bin or deleted forever, whatever the other person did."""
from apps.core.db import db_cursor

# What each folder shows, from the point of view of "me" (%(me)s).
_FOLDERS = {
    'inbox': {
        'where': 'm.receiver_id = %(me)s AND m.receiver_binned_at IS NULL AND NOT m.receiver_purged',
        'other': 'm.sender_id',
    },
    'sent': {
        'where': 'm.sender_id = %(me)s AND m.sender_binned_at IS NULL AND NOT m.sender_purged',
        'other': 'm.receiver_id',
    },
}


_BIN_WHERE = """((m.receiver_id = %(me)s AND m.receiver_binned_at IS NOT NULL AND NOT m.receiver_purged)
              OR (m.sender_id = %(me)s AND m.sender_binned_at IS NOT NULL AND NOT m.sender_purged))"""


def count_folder(me, folder):
    where = _BIN_WHERE if folder == 'bin' else _FOLDERS[folder]['where']
    with db_cursor() as cur:
        cur.execute(f'SELECT COUNT(*) AS n FROM mail m WHERE {where}', {'me': me})
        return cur.fetchone()['n']


def list_bin(me, limit, offset):
    """My Bin: mail I received and mail I sent that I moved to the bin, most recently binned first."""
    with db_cursor() as cur:
        cur.execute(f"""
            SELECT m.mail_id, m.subject, LEFT(m.body, 100) AS snippet, m.sent_at, m.is_read,
                   (m.sender_id = %(me)s) AS is_sender,
                   u.userid AS other_id, u.username AS other_name, (u.avatar_data IS NOT NULL) AS other_has_avatar
            FROM mail m
            JOIN users u ON u.userid = CASE WHEN m.sender_id = %(me)s THEN m.receiver_id ELSE m.sender_id END
            WHERE {_BIN_WHERE}
            ORDER BY CASE WHEN m.sender_id = %(me)s THEN m.sender_binned_at ELSE m.receiver_binned_at END DESC,
                     m.mail_id DESC
            LIMIT %(limit)s OFFSET %(offset)s
        """, {'me': me, 'limit': limit, 'offset': offset})
        return cur.fetchall()


def list_folder(me, folder, limit, offset):
    """One page of a folder, newest first. `other_*` is the sender (Inbox) or the receiver (Sent)."""
    spec = _FOLDERS[folder]
    with db_cursor() as cur:
        cur.execute(f"""
            SELECT m.mail_id, m.subject, LEFT(m.body, 100) AS snippet, m.sent_at, m.is_read,
                   u.userid AS other_id, u.username AS other_name, (u.avatar_data IS NOT NULL) AS other_has_avatar
            FROM mail m
            JOIN users u ON u.userid = {spec['other']}
            WHERE {spec['where']}
            ORDER BY m.sent_at DESC, m.mail_id DESC
            LIMIT %(limit)s OFFSET %(offset)s
        """, {'me': me, 'limit': limit, 'offset': offset})
        return cur.fetchall()


def get_mail(me, mail_id):
    """A mail I took part in and have not deleted forever, or None. Adds is_sender / is_binned."""
    with db_cursor() as cur:
        cur.execute("""
            SELECT m.mail_id, m.sender_id, m.receiver_id, m.subject, m.body, m.sent_at, m.is_read,
                   m.sender_binned_at, m.receiver_binned_at,
                   s.username AS sender_name, (s.avatar_data IS NOT NULL) AS sender_has_avatar,
                   r.username AS receiver_name, (r.avatar_data IS NOT NULL) AS receiver_has_avatar
            FROM mail m
            JOIN users s ON s.userid = m.sender_id
            JOIN users r ON r.userid = m.receiver_id
            WHERE m.mail_id = %(id)s
              AND ((m.sender_id = %(me)s AND NOT m.sender_purged)
                OR (m.receiver_id = %(me)s AND NOT m.receiver_purged))
        """, {'id': mail_id, 'me': me})
        row = cur.fetchone()
    if row is None:
        return None
    row['is_sender'] = row['sender_id'] == me
    row['is_binned'] = (row['sender_binned_at'] if row['is_sender'] else row['receiver_binned_at']) is not None
    return row


def mark_read(me, mail_id):
    """Mark a mail I received as read. Returns True when it was unread before."""
    with db_cursor(commit=True) as cur:
        cur.execute("""UPDATE mail SET is_read = TRUE
                       WHERE mail_id = %s AND receiver_id = %s AND NOT is_read""", (mail_id, me))
        return cur.rowcount == 1


def find_user_by_username(username):
    with db_cursor() as cur:
        cur.execute("""SELECT userid, username, is_restricted, mail_from FROM users
                       WHERE LOWER(username) = LOWER(%s)""", (username,))
        return cur.fetchone()


def are_friends(me, other):
    with db_cursor() as cur:
        cur.execute("""SELECT 1 FROM friendship
                       WHERE user1_id = LEAST(%s, %s) AND user2_id = GREATEST(%s, %s)""", (me, other, me, other))
        return cur.fetchone() is not None


def friend_usernames(me, limit):
    """Usernames offered as suggestions in the To box."""
    with db_cursor() as cur:
        cur.execute("""
            SELECT u.username
            FROM friendship f
            JOIN users u ON u.userid = CASE WHEN f.user1_id = %(me)s THEN f.user2_id ELSE f.user1_id END
            WHERE (f.user1_id = %(me)s OR f.user2_id = %(me)s) AND NOT u.is_restricted
            ORDER BY LOWER(u.username)
            LIMIT %(limit)s
        """, {'me': me, 'limit': limit})
        return [r['username'] for r in cur.fetchall()]


def send_mail(me, receiver_id, subject, body):
    with db_cursor(commit=True) as cur:
        cur.execute("""INSERT INTO mail (sender_id, receiver_id, subject, body)
                       VALUES (%s, %s, %s, %s) RETURNING mail_id""", (me, receiver_id, subject, body))
        return cur.fetchone()['mail_id']


# --- Bin actions. Each only changes MY side of the mail. -----------------------

def move_to_bin(me, mail_id):
    """Inbox/Sent -> Bin. Returns True when something moved."""
    with db_cursor(commit=True) as cur:
        cur.execute("""
            UPDATE mail SET
              receiver_binned_at = CASE WHEN receiver_id = %(me)s THEN NOW() ELSE receiver_binned_at END,
              sender_binned_at   = CASE WHEN sender_id   = %(me)s THEN NOW() ELSE sender_binned_at END
            WHERE mail_id = %(id)s
              AND ((receiver_id = %(me)s AND receiver_binned_at IS NULL AND NOT receiver_purged)
                OR (sender_id   = %(me)s AND sender_binned_at   IS NULL AND NOT sender_purged))
        """, {'me': me, 'id': mail_id})
        return cur.rowcount == 1


def restore(me, mail_id):
    """Bin -> where it came from. Returns True when something was restored."""
    with db_cursor(commit=True) as cur:
        cur.execute("""
            UPDATE mail SET
              receiver_binned_at = CASE WHEN receiver_id = %(me)s THEN NULL ELSE receiver_binned_at END,
              sender_binned_at   = CASE WHEN sender_id   = %(me)s THEN NULL ELSE sender_binned_at END
            WHERE mail_id = %(id)s
              AND ((receiver_id = %(me)s AND receiver_binned_at IS NOT NULL AND NOT receiver_purged)
                OR (sender_id   = %(me)s AND sender_binned_at   IS NOT NULL AND NOT sender_purged))
        """, {'me': me, 'id': mail_id})
        return cur.rowcount == 1


def _purge(cur, me, mail_id=None):
    """Delete forever (only what is in my Bin). The row itself goes once both people did it."""
    cur.execute("""
        UPDATE mail SET
          receiver_purged = CASE WHEN receiver_id = %(me)s THEN TRUE ELSE receiver_purged END,
          sender_purged   = CASE WHEN sender_id   = %(me)s THEN TRUE ELSE sender_purged END
        WHERE (%(id)s::int IS NULL OR mail_id = %(id)s)
          AND ((receiver_id = %(me)s AND receiver_binned_at IS NOT NULL AND NOT receiver_purged)
            OR (sender_id   = %(me)s AND sender_binned_at   IS NOT NULL AND NOT sender_purged))
    """, {'me': me, 'id': mail_id})
    count = cur.rowcount
    cur.execute("""DELETE FROM mail
                   WHERE sender_purged AND receiver_purged
                     AND (sender_id = %(me)s OR receiver_id = %(me)s)""", {'me': me})
    return count


def purge(me, mail_id):
    with db_cursor(commit=True) as cur:
        return _purge(cur, me, mail_id) == 1


def empty_bin(me):
    """Delete forever everything in my Bin. Returns how many mails were deleted."""
    with db_cursor(commit=True) as cur:
        return _purge(cur, me)