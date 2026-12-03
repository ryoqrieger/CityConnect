"""All SQL for events. "Past" is decided against the site's local time, passed in as %(now)s."""
from apps.core.db import db_cursor

_SELECT = """
    SELECT e.event_id, e.event_name, e.event_description, e.event_date, e.event_time,
           e.group_id, e.creator_id, e.city_code, e.postal_code, e.capacity,
           g.group_name, g.is_private, c.city_name, n.area_name, cu.username AS creator_name,
           (SELECT COUNT(*) FROM event_participation p WHERE p.event_id = e.event_id) AS going_count,
           EXISTS (SELECT 1 FROM event_participation p
                   WHERE p.event_id = e.event_id AND p.userid = %(me)s) AS i_am_going,
           (SELECT ug.role FROM user_group ug WHERE ug.group_id = e.group_id AND ug.userid = %(me)s) AS my_role,
           (e.event_date + e.event_time) < %(now)s AS is_past
    FROM event e
    JOIN grouptable g ON g.group_id = e.group_id
    JOIN users cu ON cu.userid = e.creator_id
    LEFT JOIN city c ON c.city_code = e.city_code
    LEFT JOIN neighborhood n ON n.postal_code = e.postal_code AND n.city_code = e.city_code
"""

_MEMBER = "EXISTS (SELECT 1 FROM user_group ug WHERE ug.group_id = e.group_id AND ug.userid = %(me)s)"
# Events of private groups are only visible to that group's members.
_VISIBLE = f"(NOT g.is_private OR {_MEMBER})"
_UPCOMING = "(e.event_date + e.event_time) >= %(now)s"

TABS = {
    'upcoming': (f"{_VISIBLE} AND {_UPCOMING}", 'e.event_date, e.event_time, e.event_id'),
    'going': (f"{_VISIBLE} AND {_UPCOMING} AND EXISTS (SELECT 1 FROM event_participation p "
              f"WHERE p.event_id = e.event_id AND p.userid = %(me)s)", 'e.event_date, e.event_time, e.event_id'),
    'groups': (f"{_MEMBER} AND {_UPCOMING}", 'e.event_date, e.event_time, e.event_id'),
    'past': (f"{_VISIBLE} AND NOT {_UPCOMING}", 'e.event_date DESC, e.event_time DESC, e.event_id DESC'),
}


def _where(tab, city_code):
    where = TABS[tab][0]
    if city_code is not None:
        where += ' AND e.city_code = %(city)s'
    return where


def count_events(me, now, tab, city_code):
    with db_cursor() as cur:
        cur.execute(f"""SELECT COUNT(*) AS n FROM event e JOIN grouptable g ON g.group_id = e.group_id
                        WHERE {_where(tab, city_code)}""", {'me': me, 'now': now, 'city': city_code})
        return cur.fetchone()['n']


def list_events(me, now, tab, city_code, limit, offset):
    with db_cursor() as cur:
        cur.execute(f"""{_SELECT} WHERE {_where(tab, city_code)}
                        ORDER BY {TABS[tab][1]} LIMIT %(limit)s OFFSET %(offset)s""",
                    {'me': me, 'now': now, 'city': city_code, 'limit': limit, 'offset': offset})
        return cur.fetchall()


def upcoming_for_group(me, now, group_id, limit):
    with db_cursor() as cur:
        cur.execute(f"""{_SELECT} WHERE e.group_id = %(gid)s AND {_UPCOMING}
                        ORDER BY e.event_date, e.event_time, e.event_id LIMIT %(limit)s""",
                    {'me': me, 'now': now, 'gid': group_id, 'limit': limit})
        return cur.fetchall()


def get_event(me, now, event_id):
    with db_cursor() as cur:
        cur.execute(f'{_SELECT} WHERE e.event_id = %(id)s', {'me': me, 'now': now, 'id': event_id})
        return cur.fetchone()


def list_attendees(event_id, limit):
    with db_cursor() as cur:
        cur.execute("""SELECT u.userid, u.username, (u.avatar_data IS NOT NULL) AS has_avatar
                       FROM event_participation p JOIN users u ON u.userid = p.userid
                       WHERE p.event_id = %s ORDER BY LOWER(u.username) LIMIT %s""", (event_id, limit))
        return cur.fetchall()


def my_admin_groups(me):
    """Groups where I am admin (to offer 'Create event' choices)."""
    with db_cursor() as cur:
        cur.execute("""SELECT g.group_id, g.group_name FROM user_group ug
                       JOIN grouptable g ON g.group_id = ug.group_id
                       WHERE ug.userid = %s AND ug.role = 'admin' ORDER BY LOWER(g.group_name)""", (me,))
        return cur.fetchall()


def get_group_for_admin(me, group_id):
    """(group_id, group_name) when I am an admin of that group, else None."""
    with db_cursor() as cur:
        cur.execute("""SELECT g.group_id, g.group_name FROM user_group ug
                       JOIN grouptable g ON g.group_id = ug.group_id
                       WHERE ug.userid = %s AND ug.group_id = %s AND ug.role = 'admin'""", (me, group_id))
        return cur.fetchone()


def group_member_ids(group_id, except_user):
    with db_cursor() as cur:
        cur.execute('SELECT userid FROM user_group WHERE group_id = %s AND userid <> %s', (group_id, except_user))
        return [r['userid'] for r in cur.fetchall()]


def create_event(me, group_id, data):
    """Create an event in a group I administer; the creator is marked as going. Returns event_id or None."""
    with db_cursor(commit=True) as cur:
        cur.execute("""
            INSERT INTO event (event_name, event_description, event_date, event_time, group_id, creator_id,
                               city_code, postal_code, capacity)
            SELECT %(name)s, %(description)s, %(date)s, %(time)s, %(gid)s, %(me)s, %(city)s, %(postal)s, %(capacity)s
            WHERE EXISTS (SELECT 1 FROM user_group WHERE group_id = %(gid)s AND userid = %(me)s AND role = 'admin')
            RETURNING event_id""", {'name': data['name'], 'description': data['description'], 'date': data['date'],
                                    'time': data['time'], 'gid': group_id, 'me': me, 'city': data['city'],
                                    'postal': data['postal'], 'capacity': data['capacity']})
        row = cur.fetchone()
        if row is None:
            return None
        cur.execute('INSERT INTO event_participation (userid, event_id) VALUES (%s, %s)', (me, row['event_id']))
        return row['event_id']


def _can_manage_sql():
    return """(e.creator_id = %(me)s OR EXISTS (SELECT 1 FROM user_group ug
              WHERE ug.group_id = e.group_id AND ug.userid = %(me)s AND ug.role = 'admin'))"""


def update_event(me, now, event_id, data):
    """'updated', 'missing', 'forbidden', 'past' or 'capacity_low' (fewer places than people going)."""
    with db_cursor(commit=True) as cur:
        cur.execute(f"""SELECT {_can_manage_sql()} AS can_manage, (e.event_date + e.event_time) < %(now)s AS is_past
                        FROM event e WHERE e.event_id = %(id)s FOR UPDATE""", {'me': me, 'now': now, 'id': event_id})
        row = cur.fetchone()
        if row is None:
            return 'missing'
        if not row['can_manage']:
            return 'forbidden'
        if row['is_past']:
            return 'past'
        if data['capacity'] is not None:
            cur.execute('SELECT COUNT(*) AS n FROM event_participation WHERE event_id = %s', (event_id,))
            if cur.fetchone()['n'] > data['capacity']:
                return 'capacity_low'
        cur.execute("""UPDATE event SET event_name = %(name)s, event_description = %(description)s,
                              event_date = %(date)s, event_time = %(time)s, city_code = %(city)s,
                              postal_code = %(postal)s, capacity = %(capacity)s
                       WHERE event_id = %(id)s""", {**data, 'id': event_id})
        return 'updated'


def delete_event(me, event_id):
    """'deleted', 'missing' or 'forbidden'."""
    with db_cursor(commit=True) as cur:
        cur.execute(f"""SELECT {_can_manage_sql()} AS can_manage FROM event e
                        WHERE e.event_id = %(id)s FOR UPDATE""", {'me': me, 'id': event_id})
        row = cur.fetchone()
        if row is None:
            return 'missing'
        if not row['can_manage']:
            return 'forbidden'
        cur.execute('DELETE FROM event WHERE event_id = %s', (event_id,))
        return 'deleted'


def join_event(me, now, event_id):
    """'joined', 'already', 'full', 'past', 'not_member' or 'missing'. The event row is locked so the
    last place cannot be taken by two people at once."""
    with db_cursor(commit=True) as cur:
        cur.execute("""SELECT e.capacity, (e.event_date + e.event_time) < %(now)s AS is_past,
                              EXISTS (SELECT 1 FROM user_group ug
                                      WHERE ug.group_id = e.group_id AND ug.userid = %(me)s) AS is_member
                       FROM event e WHERE e.event_id = %(id)s FOR UPDATE""", {'me': me, 'now': now, 'id': event_id})
        event = cur.fetchone()
        if event is None:
            return 'missing'
        if not event['is_member']:
            return 'not_member'
        if event['is_past']:
            return 'past'
        cur.execute('SELECT 1 FROM event_participation WHERE userid = %s AND event_id = %s', (me, event_id))
        if cur.fetchone():
            return 'already'
        if event['capacity'] is not None:
            cur.execute('SELECT COUNT(*) AS n FROM event_participation WHERE event_id = %s', (event_id,))
            if cur.fetchone()['n'] >= event['capacity']:
                return 'full'
        cur.execute('INSERT INTO event_participation (userid, event_id) VALUES (%s, %s)', (me, event_id))
        return 'joined'


def leave_event(me, now, event_id):
    """'left', 'not_going', 'past' or 'missing'. Attendance of finished events is kept (ratings use it)."""
    with db_cursor(commit=True) as cur:
        cur.execute("""SELECT (event_date + event_time) < %(now)s AS is_past FROM event
                       WHERE event_id = %(id)s FOR UPDATE""", {'now': now, 'id': event_id})
        event = cur.fetchone()
        if event is None:
            return 'missing'
        if event['is_past']:
            return 'past'
        cur.execute('DELETE FROM event_participation WHERE userid = %s AND event_id = %s', (me, event_id))
        return 'left' if cur.rowcount == 1 else 'not_going'