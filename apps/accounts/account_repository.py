"""SQL for the account settings pages: the account summary, sign out everywhere, data download and deletion."""
from apps.core.db import db_cursor
from apps.events.repository import promote_waiting
from apps.groups.repository import ensure_admin


def get_account(user_id):
    """What the Settings page shows: the person's own email (never shown to anyone else) and sign-up date."""
    with db_cursor() as cur:
        cur.execute("""SELECT userid, username, email, is_admin, created_at, profile_visibility, mail_from, searchable
                       FROM users WHERE userid = %s""", (user_id,))
        return cur.fetchone()


def sign_out_everywhere(user_id):
    """Raise the session counter: every session signed before now stops working."""
    with db_cursor(commit=True) as cur:
        cur.execute('UPDATE users SET session_epoch = session_epoch + 1 WHERE userid = %s', (user_id,))


# --- Deleting an account -------------------------------------------------------
def delete_summary(user_id, now):
    """Counts of what deleting the account would remove or keep, for the confirmation page."""
    with db_cursor() as cur:
        cur.execute("""
            SELECT
              (SELECT COUNT(*) FROM mail WHERE sender_id = %(u)s OR receiver_id = %(u)s)          AS mail,
              (SELECT COUNT(*) FROM grouppost WHERE userid = %(u)s)                                AS posts,
              (SELECT COUNT(*) FROM groupcomment WHERE userid = %(u)s)                             AS comments,
              (SELECT COUNT(*) FROM friendship WHERE %(u)s IN (user1_id, user2_id))                AS friends,
              (SELECT COUNT(*) FROM user_rating WHERE rater_id = %(u)s OR ratee_id = %(u)s)        AS ratings,
              (SELECT COUNT(*) FROM event WHERE creator_id = %(u)s)                                AS events,
              (SELECT COUNT(DISTINCT p.userid) FROM event e JOIN event_participation p ON p.event_id = e.event_id
                WHERE e.creator_id = %(u)s AND p.userid <> %(u)s
                  AND (e.event_date + e.event_time) >= %(now)s)                                    AS attendees_told,
              (SELECT COUNT(*) FROM grouptable WHERE created_by = %(u)s)                           AS groups_kept,
              (SELECT COUNT(*) FROM user_group WHERE userid = %(u)s)                               AS memberships
        """, {'u': user_id, 'now': now})
        summary = cur.fetchone()
        # groups where this person is the only admin, and who would take over (same rule as ensure_admin)
        cur.execute("""
            SELECT g.group_name,
                   (SELECT u.username FROM user_group m JOIN users u ON u.userid = m.userid
                     WHERE m.group_id = g.group_id AND m.userid <> %(u)s AND NOT u.is_restricted
                     ORDER BY m.joined_at, m.userid LIMIT 1) AS successor
              FROM user_group mine JOIN grouptable g ON g.group_id = mine.group_id
             WHERE mine.userid = %(u)s AND mine.role = 'admin'
               AND NOT EXISTS (SELECT 1 FROM user_group o WHERE o.group_id = g.group_id
                                AND o.role = 'admin' AND o.userid <> %(u)s)
             ORDER BY LOWER(g.group_name), g.group_id
        """, {'u': user_id})
        summary['sole_admin_of'] = cur.fetchall()
        return summary


def delete_account(user_id, now):
    """
    Delete the account in ONE transaction; the database's ON DELETE rules remove the person's mail (both
    sides), posts, comments, friendships, ratings, events they created and so on. Groups they created
    stay (the creator becomes empty), and a group left without an admin gets one (see ensure_admin).

    Returns {'status': 'missing'} or {'status': 'last_admin'} (nothing changed), or
    {'status': 'deleted', 'username', 'email', 'cancelled': [{'event_name', 'attendee_ids'}, ...]} where
    `cancelled` are the upcoming events whose attendees should be told.
    """
    with db_cursor(commit=True) as cur:
        cur.execute('SELECT username, email, is_admin FROM users WHERE userid = %s FOR UPDATE', (user_id,))
        user = cur.fetchone()
        if user is None:
            return {'status': 'missing'}
        if user['is_admin']:
            # lock every other admin row, so two admins deleting themselves at once cannot both succeed
            cur.execute("""SELECT userid FROM users
                           WHERE is_admin AND NOT is_restricted AND userid <> %s FOR UPDATE""", (user_id,))
            if not cur.fetchall():
                return {'status': 'last_admin'}
        cur.execute("""SELECT e.event_id, e.event_name, p.userid
                       FROM event e JOIN event_participation p ON p.event_id = e.event_id
                       WHERE e.creator_id = %s AND p.userid <> %s AND (e.event_date + e.event_time) >= %s
                       ORDER BY e.event_id, p.userid""", (user_id, user_id, now))
        events = {}
        for row in cur.fetchall():
            events.setdefault(row['event_id'], {'event_name': row['event_name'], 'attendee_ids': []})
            events[row['event_id']]['attendee_ids'].append(row['userid'])
        # events they were going to (made by others, still to come) may have people waiting for a place
        cur.execute("""SELECT e.event_id, e.event_name FROM event e
                       JOIN event_participation p ON p.event_id = e.event_id AND p.userid = %s
                       WHERE e.creator_id <> %s AND e.capacity IS NOT NULL AND (e.event_date + e.event_time) >= %s
                       ORDER BY e.event_id FOR UPDATE OF e""", (user_id, user_id, now))
        attended = cur.fetchall()
        # lock the memberships of their groups first (always in the same order), so that two admins
        # deleting their accounts at once cannot both believe the other one is still in charge
        cur.execute("""SELECT group_id FROM user_group
                       WHERE group_id IN (SELECT group_id FROM user_group WHERE userid = %s)
                       ORDER BY group_id, userid FOR UPDATE""", (user_id,))
        cur.execute("""SELECT g.group_id, g.group_name FROM user_group ug
                       JOIN grouptable g ON g.group_id = ug.group_id
                       WHERE ug.userid = %s ORDER BY g.group_id""", (user_id,))
        groups = cur.fetchall()
        cur.execute('DELETE FROM users WHERE userid = %s', (user_id,))
        new_admins = []
        for group in groups:
            successor = ensure_admin(cur, group['group_id'])
            if successor is not None:
                new_admins.append({'group_id': group['group_id'], 'group_name': group['group_name'],
                                   'user_id': successor})
        moved = []
        for event in attended:
            ids = promote_waiting(cur, event['event_id'])
            if ids:
                moved.append({'event_id': event['event_id'], 'event_name': event['event_name'], 'user_ids': ids})
        return {'status': 'deleted', 'username': user['username'], 'email': user['email'],
                'cancelled': list(events.values()), 'promoted': moved, 'new_admins': new_admins}


# --- Download my data ----------------------------------------------------------
def _all(cur, sql, params):
    cur.execute(sql, params)
    return [dict(r) for r in cur.fetchall()]


def export_data(user_id):
    """
    Everything the person created or owns, as plain data for a JSON file. It holds other people only by
    username: never their email, and never this person's password hash or photo.
    """
    p = {'u': user_id}
    with db_cursor() as cur:
        cur.execute("""SELECT u.username, u.email, u.gender, u.bio, u.created_at, u.profile_visibility, u.mail_from,
                              u.searchable, (u.avatar_data IS NOT NULL) AS has_photo, c.city_name, n.area_name
                       FROM users u LEFT JOIN city c ON c.city_code = u.city_code
                            LEFT JOIN neighborhood n ON n.postal_code = u.postal_code AND n.city_code = u.city_code
                       WHERE u.userid = %(u)s""", p)
        row = cur.fetchone()
        account = {'username': row['username'], 'email': row['email'], 'gender': row['gender'],
                   'city': row['city_name'], 'neighborhood': row['area_name'], 'bio': row['bio'],
                   'joined': row['created_at'], 'has_photo': row['has_photo'],
                   'privacy': {'profile_visibility': row['profile_visibility'], 'mail_from': row['mail_from'],
                               'searchable': row['searchable']}}
        return {
            'account': account,
            'interests': [r['interest_name'] for r in _all(
                cur, """SELECT i.interest_name FROM user_interest ui JOIN interest i ON i.interest_id = ui.interest_id
                        WHERE ui.userid = %(u)s ORDER BY i.interest_name""", p)],
            'friends': _all(cur, """SELECT u.username, f.created_at AS since
                                    FROM friendship f JOIN users u ON u.userid = CASE WHEN f.user1_id = %(u)s
                                                                                     THEN f.user2_id ELSE f.user1_id END
                                    WHERE %(u)s IN (f.user1_id, f.user2_id) ORDER BY u.username""", p),
            'friend_requests_waiting': _all(
                cur, """SELECT CASE WHEN r.sender_id = %(u)s THEN 'sent' ELSE 'received' END AS direction,
                               u.username AS other_person, r.request_time AS date
                        FROM friendrequest r JOIN users u ON u.userid = CASE WHEN r.sender_id = %(u)s
                                                                           THEN r.receiver_id ELSE r.sender_id END
                        WHERE r.status = 'pending' AND %(u)s IN (r.sender_id, r.receiver_id)
                        ORDER BY r.request_time""", p),
            'blocked_people': _all(cur, """SELECT u.username, b.created_at AS blocked_on
                                           FROM user_block b JOIN users u ON u.userid = b.blocked_id
                                           WHERE b.blocker_id = %(u)s ORDER BY b.created_at""", p),
            'groups': _all(cur, """SELECT g.group_name AS group, ug.role, ug.joined_at AS joined,
                                          (g.created_by = %(u)s) AS created_by_me
                                   FROM user_group ug JOIN grouptable g ON g.group_id = ug.group_id
                                   WHERE ug.userid = %(u)s ORDER BY ug.joined_at""", p),
            'group_invitations': _all(
                cur, """SELECT g.group_name AS group, CASE WHEN i.userid = %(u)s THEN 'received' ELSE 'sent' END
                                     AS direction, u.username AS other_person, i.created_at AS date
                        FROM group_invite i JOIN grouptable g ON g.group_id = i.group_id
                             JOIN users u ON u.userid = CASE WHEN i.userid = %(u)s THEN i.invited_by ELSE i.userid END
                        WHERE %(u)s IN (i.userid, i.invited_by) ORDER BY i.created_at""", p),
            'posts': _all(cur, """SELECT g.group_name AS group, p.content, p.post_time AS posted
                                  FROM grouppost p JOIN grouptable g ON g.group_id = p.group_id
                                  WHERE p.userid = %(u)s ORDER BY p.post_time""", p),
            'comments': _all(cur, """SELECT g.group_name AS group, c.content, c.comment_time AS commented
                                     FROM groupcomment c JOIN grouppost p ON p.post_id = c.post_id
                                          JOIN grouptable g ON g.group_id = p.group_id
                                     WHERE c.userid = %(u)s ORDER BY c.comment_time""", p),
            'events_created': _all(cur, """SELECT e.event_name AS name, e.event_description AS description,
                                                  e.event_date AS date, e.event_time AS time, g.group_name AS group
                                           FROM event e JOIN grouptable g ON g.group_id = e.group_id
                                           WHERE e.creator_id = %(u)s ORDER BY e.event_date, e.event_time""", p),
            'events_joined': _all(cur, """SELECT e.event_name AS name, e.event_date AS date, e.event_time AS time,
                                                 g.group_name AS group
                                          FROM event_participation ep JOIN event e ON e.event_id = ep.event_id
                                               JOIN grouptable g ON g.group_id = e.group_id
                                          WHERE ep.userid = %(u)s ORDER BY e.event_date, e.event_time""", p),
            'event_waitlists': _all(cur, """SELECT e.event_name AS name, e.event_date AS date, e.event_time AS time,
                                                    w.joined_at AS waiting_since
                                             FROM event_waitlist w JOIN event e ON e.event_id = w.event_id
                                             WHERE w.userid = %(u)s ORDER BY w.joined_at""", p),
            'ratings_given': _all(cur, """SELECT u.username AS rated_person, r.rating, r.comments, r.created_at AS date
                                          FROM user_rating r JOIN users u ON u.userid = r.ratee_id
                                          WHERE r.rater_id = %(u)s ORDER BY r.created_at""", p),
            'ratings_received': _all(cur, """SELECT u.username AS from_person, r.rating, r.comments, r.created_at AS date
                                             FROM user_rating r JOIN users u ON u.userid = r.rater_id
                                             WHERE r.ratee_id = %(u)s ORDER BY r.created_at""", p),
            'mail_sent': _all(cur, """SELECT u.username AS to_person, m.subject, m.body, m.sent_at AS date
                                      FROM mail m JOIN users u ON u.userid = m.receiver_id
                                      WHERE m.sender_id = %(u)s AND NOT m.sender_purged ORDER BY m.sent_at""", p),
            'mail_received': _all(cur, """SELECT u.username AS from_person, m.subject, m.body, m.sent_at AS date
                                          FROM mail m JOIN users u ON u.userid = m.sender_id
                                          WHERE m.receiver_id = %(u)s AND NOT m.receiver_purged ORDER BY m.sent_at""", p),
            'notifications': _all(cur, """SELECT notif_type AS type, message, is_read, created_at AS date
                                          FROM notification WHERE recipient_id = %(u)s ORDER BY created_at""", p),
            'reports_filed': _all(cur, """SELECT target_type, target_label AS about, reason, details, status,
                                                 created_at AS date
                                          FROM report WHERE reporter_id = %(u)s ORDER BY created_at""", p),
        }