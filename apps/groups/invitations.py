"""
Invitations to private groups. A row in group_invite is a waiting invitation; accepting, declining or
cancelling removes it. An invitation is LIVE (shown, and able to be accepted) only while the group is
still private, the person who sent it is still one of its admins and is still the invitee's friend.
"""
from apps.core.components import GROUP_INVITES_SHOWN
from apps.core.db import db_cursor
from apps.groups.repository import _lock_members

# `i` is the invitation and `g` its group, in every query below
_LIVE = """g.is_private
   AND EXISTS (SELECT 1 FROM user_group a WHERE a.group_id = i.group_id
                AND a.userid = i.invited_by AND a.role = 'admin')
   AND EXISTS (SELECT 1 FROM friendship f WHERE f.user1_id = LEAST(i.userid, i.invited_by)
                AND f.user2_id = GREATEST(i.userid, i.invited_by))"""


def invite(actor, group_id, username):
    """
    An admin invites a FRIEND to a PRIVATE group. Returns (outcome, user). The outcome is 'invited',
    'forbidden', 'public', 'not_found', 'restricted', 'member', 'not_friend' or 'pending'.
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
            return 'restricted', user
        if user['userid'] in roles:
            return 'member', user
        cur.execute("""SELECT 1 FROM friendship
                       WHERE user1_id = LEAST(%s, %s) AND user2_id = GREATEST(%s, %s)""",
                    (actor, user['userid'], actor, user['userid']))
        if cur.fetchone() is None:
            return 'not_friend', user
        cur.execute(f"""SELECT 1 FROM group_invite i JOIN grouptable g ON g.group_id = i.group_id
                        WHERE i.group_id = %s AND i.userid = %s AND {_LIVE}""", (group_id, user['userid']))
        if cur.fetchone() is not None:
            return 'pending', user
        # a row may be left from an admin who has since stepped down: the new invitation replaces it
        cur.execute("""INSERT INTO group_invite (group_id, userid, invited_by) VALUES (%s, %s, %s)
                       ON CONFLICT (group_id, userid)
                       DO UPDATE SET invited_by = EXCLUDED.invited_by, created_at = NOW()""",
                    (group_id, user['userid'], actor))
        return 'invited', user


def cancel(actor, group_id, user_id):
    """'cancelled', 'forbidden' or 'missing'. Any admin may cancel any invitation of the group."""
    with db_cursor(commit=True) as cur:
        roles = _lock_members(cur, group_id)
        if roles.get(actor) != 'admin':
            return 'forbidden'
        cur.execute('DELETE FROM group_invite WHERE group_id = %s AND userid = %s', (group_id, user_id))
        return 'cancelled' if cur.rowcount else 'missing'


def accept(me, group_id):
    """'accepted', or 'gone' when there is no live invitation."""
    with db_cursor(commit=True) as cur:
        _lock_members(cur, group_id)
        cur.execute(f"""DELETE FROM group_invite i USING grouptable g
                        WHERE g.group_id = i.group_id AND i.group_id = %s AND i.userid = %s AND {_LIVE}""",
                    (group_id, me))
        if not cur.rowcount:
            return 'gone'
        cur.execute("""INSERT INTO user_group (userid, group_id, role) VALUES (%s, %s, 'member')
                       ON CONFLICT DO NOTHING""", (me, group_id))
        return 'accepted'


def decline(me, group_id):
    """'declined' or 'gone'. Nobody is told."""
    with db_cursor(commit=True) as cur:
        cur.execute('DELETE FROM group_invite WHERE group_id = %s AND userid = %s', (group_id, me))
        return 'declined' if cur.rowcount else 'gone'


def for_user(me):
    """My live invitations, newest first."""
    with db_cursor() as cur:
        cur.execute(f"""SELECT g.group_id, g.group_name, g.description, u.username AS invited_by_name,
                               (SELECT COUNT(*) FROM user_group m WHERE m.group_id = g.group_id) AS member_count
                        FROM group_invite i
                             JOIN grouptable g ON g.group_id = i.group_id
                             JOIN users u ON u.userid = i.invited_by
                        WHERE i.userid = %s AND {_LIVE}
                        ORDER BY i.created_at DESC, g.group_id LIMIT %s""", (me, GROUP_INVITES_SHOWN))
        return cur.fetchall()


def for_group(group_id):
    """The group's live invitations, newest first, for its admins."""
    with db_cursor() as cur:
        cur.execute(f"""SELECT u.userid, u.username, b.username AS invited_by_name, i.created_at
                        FROM group_invite i
                             JOIN grouptable g ON g.group_id = i.group_id
                             JOIN users u ON u.userid = i.userid
                             JOIN users b ON b.userid = i.invited_by
                        WHERE i.group_id = %s AND {_LIVE}
                        ORDER BY i.created_at DESC, u.userid LIMIT %s""", (group_id, GROUP_INVITES_SHOWN))
        return cur.fetchall()