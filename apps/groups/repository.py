"""All SQL for groups, posts and comments."""
from psycopg2 import errors as pg_errors  # noqa: F401

from apps.core.db import db_cursor

# Fixed SQL fragments (never user input) for the two list tabs
_TAB_CONDITIONS = {
    'discover': 'NOT g.is_private',
    'mine': 'EXISTS (SELECT 1 FROM user_group x WHERE x.group_id = g.group_id AND x.userid = %(me)s)',
}
_INTEREST_FILTER = """(%(interest)s::int IS NULL OR EXISTS
    (SELECT 1 FROM group_interest gi WHERE gi.group_id = g.group_id AND gi.interest_id = %(interest)s))"""

_GROUP_COLUMNS = """
    g.group_id, g.group_name, g.description, g.is_private, g.created_at,
    (SELECT COUNT(*) FROM user_group ug WHERE ug.group_id = g.group_id) AS member_count,
    (SELECT ARRAY_AGG(i.interest_name ORDER BY i.interest_name)
       FROM group_interest gi JOIN interest i ON i.interest_id = gi.interest_id
      WHERE gi.group_id = g.group_id) AS interests,
    (SELECT ug.role FROM user_group ug WHERE ug.group_id = g.group_id AND ug.userid = %(me)s) AS my_role
"""


def count_groups(me, tab, interest_id):
    with db_cursor() as cur:
        cur.execute(f"""SELECT COUNT(*) AS n FROM grouptable g
                        WHERE {_TAB_CONDITIONS[tab]} AND {_INTEREST_FILTER}""",
                    {'me': me, 'interest': interest_id})
        return cur.fetchone()['n']


def list_groups(me, tab, interest_id, limit, offset):
    with db_cursor() as cur:
        cur.execute(f"""SELECT {_GROUP_COLUMNS} FROM grouptable g
                        WHERE {_TAB_CONDITIONS[tab]} AND {_INTEREST_FILTER}
                        ORDER BY member_count DESC, LOWER(g.group_name), g.group_id
                        LIMIT %(limit)s OFFSET %(offset)s""",
                    {'me': me, 'interest': interest_id, 'limit': limit, 'offset': offset})
        return cur.fetchall()


def get_group(group_id, me):
    with db_cursor() as cur:
        cur.execute(f"""SELECT {_GROUP_COLUMNS},
                               (SELECT u.username FROM users u WHERE u.userid = g.created_by) AS creator
                        FROM grouptable g WHERE g.group_id = %(gid)s""", {'me': me, 'gid': group_id})
        return cur.fetchone()


def list_members(group_id, limit):
    with db_cursor() as cur:
        cur.execute("""SELECT u.userid, u.username, (u.avatar_data IS NOT NULL) AS has_avatar, ug.role
                       FROM user_group ug JOIN users u ON u.userid = ug.userid
                       WHERE ug.group_id = %s
                       ORDER BY (ug.role = 'admin') DESC, ug.joined_at, u.userid
                       LIMIT %s""", (group_id, limit))
        return cur.fetchall()


def create_group(me, name, description, is_private, interest_ids):
    """Create the group, make the creator its admin and store its interests: one transaction."""
    with db_cursor(commit=True) as cur:
        cur.execute("""INSERT INTO grouptable (group_name, description, created_by, is_private)
                       VALUES (%s, %s, %s, %s) RETURNING group_id""", (name, description, me, is_private))
        group_id = cur.fetchone()['group_id']
        cur.execute("INSERT INTO user_group (userid, group_id, role) VALUES (%s, %s, 'admin')", (me, group_id))
        cur.executemany('INSERT INTO group_interest (group_id, interest_id) VALUES (%s, %s)',
                        [(group_id, i) for i in interest_ids])
        return group_id


def join_group(me, group_id):
    """
    Returns (outcome, new_admin_id). The outcome is 'joined', 'already', or 'missing' (no such PUBLIC group).
    new_admin_id is set when the group had no admin and somebody (maybe the joiner) became one.
    """
    with db_cursor(commit=True) as cur:
        # the group row is locked so two people joining an empty group cannot both become its admin
        cur.execute('SELECT is_private FROM grouptable WHERE group_id = %s FOR NO KEY UPDATE', (group_id,))
        group = cur.fetchone()
        if group is None or group['is_private']:
            return 'missing', None
        cur.execute("""INSERT INTO user_group (userid, group_id) VALUES (%s, %s)
                       ON CONFLICT DO NOTHING""", (me, group_id))
        if not cur.rowcount:
            return 'already', None
        return 'joined', ensure_admin(cur, group_id)


def leave_group(me, group_id):
    """
    'left', 'not_member', 'only_admin' (others still need an admin) or 'only_member'.
    The membership rows are locked while counting, so two admins leaving at the
    same moment cannot both succeed and leave a group with nobody in charge.
    """
    with db_cursor(commit=True) as cur:
        cur.execute("""SELECT userid, role FROM user_group WHERE group_id = %s ORDER BY userid FOR UPDATE""",
                    (group_id,))
        members = cur.fetchall()
        mine = next((m for m in members if m['userid'] == me), None)
        if mine is None:
            return 'not_member'
        if len(members) == 1:
            return 'only_member'
        if mine['role'] == 'admin' and sum(1 for m in members if m['role'] == 'admin') == 1:
            return 'only_admin'
        cur.execute('DELETE FROM user_group WHERE userid = %s AND group_id = %s', (me, group_id))
        return 'left'


# --- Keeping every group in somebody's care ----------------------------------------
def ensure_admin(cur, group_id):
    """
    If the group has members but no admin, make the longest-standing member (suspended accounts
    are passed over) its admin. Returns that person's id, or None when nothing changed.
    Runs inside the caller's transaction.
    """
    roles = _lock_members(cur, group_id)
    if not roles or 'admin' in roles.values():
        return None
    cur.execute("""SELECT ug.userid FROM user_group ug JOIN users u ON u.userid = ug.userid
                   WHERE ug.group_id = %s AND NOT u.is_restricted
                   ORDER BY ug.joined_at, ug.userid LIMIT 1""", (group_id,))
    row = cur.fetchone()
    if row is None:
        return None
    cur.execute("UPDATE user_group SET role = 'admin' WHERE group_id = %s AND userid = %s",
                (group_id, row['userid']))
    return row['userid']


def fix_groups_without_admin():
    """Give an admin to every group that has members but none. Returns [(group_id, group_name, user_id)]."""
    with db_cursor() as cur:
        cur.execute("""SELECT g.group_id, g.group_name FROM grouptable g
                       WHERE EXISTS (SELECT 1 FROM user_group ug WHERE ug.group_id = g.group_id)
                         AND NOT EXISTS (SELECT 1 FROM user_group ug
                                         WHERE ug.group_id = g.group_id AND ug.role = 'admin')
                       ORDER BY g.group_id""")
        orphans = cur.fetchall()
    fixed = []
    for group in orphans:
        with db_cursor(commit=True) as cur:
            user_id = ensure_admin(cur, group['group_id'])
        if user_id is not None:
            fixed.append((group['group_id'], group['group_name'], user_id))
    return fixed


def count_admins(group_id):
    with db_cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM user_group WHERE group_id = %s AND role = 'admin'", (group_id,))
        return cur.fetchone()['n']


def hand_over(actor, group_id, target):
    """
    Make `target` an admin and leave the group, in one transaction.
    Returns 'handed', 'forbidden' (actor is not an admin), 'self', 'missing' or 'restricted'.
    """
    with db_cursor(commit=True) as cur:
        roles = _lock_members(cur, group_id)
        if roles.get(actor) != 'admin':
            return 'forbidden'
        if target == actor:
            return 'self'
        if target not in roles:
            return 'missing'
        cur.execute('SELECT is_restricted FROM users WHERE userid = %s', (target,))
        if cur.fetchone()['is_restricted']:
            return 'restricted'
        cur.execute("UPDATE user_group SET role = 'admin' WHERE group_id = %s AND userid = %s", (group_id, target))
        cur.execute('DELETE FROM user_group WHERE group_id = %s AND userid = %s', (group_id, actor))
        return 'handed'


def step_down(actor, group_id):
    """An admin becomes a member. Returns 'done', 'not_admin' or 'only_admin'."""
    with db_cursor(commit=True) as cur:
        roles = _lock_members(cur, group_id)
        if roles.get(actor) != 'admin':
            return 'not_admin'
        if list(roles.values()).count('admin') == 1:
            return 'only_admin'
        cur.execute("UPDATE user_group SET role = 'member' WHERE group_id = %s AND userid = %s", (group_id, actor))
        return 'done'


# --- Posts and comments -----------------------------------------------------------
def count_posts(group_id):
    with db_cursor() as cur:
        cur.execute('SELECT COUNT(*) AS n FROM grouppost WHERE group_id = %s', (group_id,))
        return cur.fetchone()['n']


def list_posts(group_id, limit, offset):
    with db_cursor() as cur:
        cur.execute("""SELECT p.post_id, p.content, p.post_time, u.userid, u.username,
                              (u.avatar_data IS NOT NULL) AS has_avatar
                       FROM grouppost p JOIN users u ON u.userid = p.userid
                       WHERE p.group_id = %s
                       ORDER BY p.post_time DESC, p.post_id DESC
                       LIMIT %s OFFSET %s""", (group_id, limit, offset))
        return cur.fetchall()


def list_comments(post_ids):
    if not post_ids:
        return []
    with db_cursor() as cur:
        cur.execute("""SELECT c.comment_id, c.post_id, c.content, c.comment_time, u.userid, u.username,
                              (u.avatar_data IS NOT NULL) AS has_avatar
                       FROM groupcomment c JOIN users u ON u.userid = c.userid
                       WHERE c.post_id = ANY(%s)
                       ORDER BY c.comment_time, c.comment_id""", (list(post_ids),))
        return cur.fetchall()


def create_post(me, group_id, content):
    """Only members can post; the membership check is part of the INSERT itself."""
    with db_cursor(commit=True) as cur:
        cur.execute("""INSERT INTO grouppost (group_id, userid, content)
                       SELECT %(g)s, %(u)s, %(c)s
                       WHERE EXISTS (SELECT 1 FROM user_group WHERE group_id = %(g)s AND userid = %(u)s)
                       RETURNING post_id""", {'g': group_id, 'u': me, 'c': content})
        return cur.fetchone() is not None


def create_comment(me, post_id, content):
    """Comment on a post of a group I belong to. Returns the group id, or None if not allowed."""
    with db_cursor(commit=True) as cur:
        cur.execute("""INSERT INTO groupcomment (post_id, userid, content)
                       SELECT p.post_id, %(u)s, %(c)s
                       FROM grouppost p
                       JOIN user_group ug ON ug.group_id = p.group_id AND ug.userid = %(u)s
                       WHERE p.post_id = %(p)s
                       RETURNING (SELECT group_id FROM grouppost WHERE post_id = %(p)s) AS group_id""",
                    {'u': me, 'c': content, 'p': post_id})
        row = cur.fetchone()
        return row['group_id'] if row else None


def delete_post(me, post_id):
    """Delete a post I wrote, or any post in a group where I am an admin. Returns its group id or None."""
    with db_cursor(commit=True) as cur:
        cur.execute("""DELETE FROM grouppost p
                       WHERE p.post_id = %(post)s
                         AND (p.userid = %(me)s OR EXISTS (SELECT 1 FROM user_group ug
                              WHERE ug.group_id = p.group_id AND ug.userid = %(me)s AND ug.role = 'admin'))
                       RETURNING p.group_id""", {'post': post_id, 'me': me})
        row = cur.fetchone()
        return row['group_id'] if row else None


def delete_comment(me, comment_id):
    """Delete my comment, or any comment in a group where I am an admin. Returns the group id or None."""
    with db_cursor(commit=True) as cur:
        cur.execute("""DELETE FROM groupcomment c USING grouppost p
                       WHERE c.comment_id = %(comment)s AND p.post_id = c.post_id
                         AND (c.userid = %(me)s OR EXISTS (SELECT 1 FROM user_group ug
                              WHERE ug.group_id = p.group_id AND ug.userid = %(me)s AND ug.role = 'admin'))
                       RETURNING p.group_id""", {'comment': comment_id, 'me': me})
        row = cur.fetchone()
        return row['group_id'] if row else None


# --- Admin tools ---------------------------------------------------------------------
def get_edit_data(group_id):
    with db_cursor() as cur:
        cur.execute('SELECT group_name, description, is_private FROM grouptable WHERE group_id = %s', (group_id,))
        row = cur.fetchone()
        cur.execute('SELECT interest_id FROM group_interest WHERE group_id = %s', (group_id,))
        row['interest_ids'] = [r['interest_id'] for r in cur.fetchall()]
        return row


def update_group(group_id, name, description, is_private, interest_ids):
    with db_cursor(commit=True) as cur:
        cur.execute("""UPDATE grouptable SET group_name = %s, description = %s, is_private = %s
                       WHERE group_id = %s""", (name, description, is_private, group_id))
        cur.execute('DELETE FROM group_interest WHERE group_id = %s', (group_id,))
        cur.executemany('INSERT INTO group_interest (group_id, interest_id) VALUES (%s, %s)',
                        [(group_id, i) for i in interest_ids])


def count_members(group_id):
    with db_cursor() as cur:
        cur.execute('SELECT COUNT(*) AS n FROM user_group WHERE group_id = %s', (group_id,))
        return cur.fetchone()['n']


def list_members_page(group_id, limit, offset):
    with db_cursor() as cur:
        cur.execute("""SELECT u.userid, u.username, (u.avatar_data IS NOT NULL) AS has_avatar,
                              ug.role, ug.joined_at
                       FROM user_group ug JOIN users u ON u.userid = ug.userid
                       WHERE ug.group_id = %s
                       ORDER BY (ug.role = 'admin') DESC, LOWER(u.username), u.userid
                       LIMIT %s OFFSET %s""", (group_id, limit, offset))
        return cur.fetchall()


def _lock_members(cur, group_id):
    """Lock every membership row of the group, so admin actions run one at a time."""
    cur.execute('SELECT userid, role FROM user_group WHERE group_id = %s ORDER BY userid FOR UPDATE', (group_id,))
    return {r['userid']: r['role'] for r in cur.fetchall()}


def remove_member(actor, group_id, target):
    """'removed', 'forbidden' (actor is not an admin), 'self' or 'missing'."""
    with db_cursor(commit=True) as cur:
        roles = _lock_members(cur, group_id)
        if roles.get(actor) != 'admin':
            return 'forbidden'
        if target == actor:
            return 'self'
        if target not in roles:
            return 'missing'
        cur.execute('DELETE FROM user_group WHERE group_id = %s AND userid = %s', (group_id, target))
        return 'removed'


def set_role(actor, group_id, target, role):
    """'changed', 'forbidden', 'self', 'missing' or 'same'. An admin cannot change their own role."""
    with db_cursor(commit=True) as cur:
        roles = _lock_members(cur, group_id)
        if roles.get(actor) != 'admin':
            return 'forbidden'
        if target == actor:
            return 'self'
        if target not in roles:
            return 'missing'
        if roles[target] == role:
            return 'same'
        cur.execute('UPDATE user_group SET role = %s WHERE group_id = %s AND userid = %s', (role, group_id, target))
        return 'changed'


def add_member_by_username(actor, group_id, username):
    """
    Admins add a FRIEND of theirs to a PRIVATE group.
    Returns 'added' (with the username) or one of: forbidden, public, not_found, restricted, not_friend, already.
    """
    with db_cursor(commit=True) as cur:
        roles = _lock_members(cur, group_id)
        if roles.get(actor) != 'admin':
            return 'forbidden', None
        cur.execute('SELECT is_private FROM grouptable WHERE group_id = %s', (group_id,))
        if not cur.fetchone()['is_private']:
            return 'public', None
        cur.execute('SELECT userid, username, is_restricted FROM users WHERE LOWER(username) = LOWER(%s)',
                    (username,))
        user = cur.fetchone()
        if user is None:
            return 'not_found', None
        if user['is_restricted']:
            return 'restricted', user['username']
        if user['userid'] in roles:
            return 'already', user['username']
        cur.execute("""SELECT 1 FROM friendship
                       WHERE user1_id = LEAST(%s, %s) AND user2_id = GREATEST(%s, %s)""",
                    (actor, user['userid'], actor, user['userid']))
        if cur.fetchone() is None:
            return 'not_friend', user['username']
        cur.execute("INSERT INTO user_group (userid, group_id, role) VALUES (%s, %s, 'member')",
                    (user['userid'], group_id))
        return 'added', user['username']


def delete_group(actor, group_id, confirm_name):
    """'deleted', 'forbidden' or 'name_mismatch'. Posts, comments, memberships and events go with it."""
    with db_cursor(commit=True) as cur:
        roles = _lock_members(cur, group_id)
        if roles.get(actor) != 'admin':
            return 'forbidden'
        cur.execute('SELECT group_name FROM grouptable WHERE group_id = %s', (group_id,))
        if cur.fetchone()['group_name'] != confirm_name:
            return 'name_mismatch'
        cur.execute('DELETE FROM grouptable WHERE group_id = %s', (group_id,))
        return 'deleted'