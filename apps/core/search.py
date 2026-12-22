"""SQL for search. Restricted accounts, blocked pairs and people who switched search off (unless they are friends)
are never listed, and private groups only to their members."""
from apps.core.blocking import not_blocked
from apps.core.db import db_cursor


def like_pattern(text):
    """Turn what the person typed into a safe ILIKE pattern ('%' and '_' lose their special meaning)."""
    escaped = text.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    return f'%{escaped}%', f'{escaped}%'


# The three places a name can match (username, neighbourhood, city) are three small separate
# searches joined with UNION. Each one can use its own index (the username one uses the
# pg_trgm index), which a single OR across joined tables cannot.
# my friends are collected once, then each candidate is tested against that small set
_IS_FRIEND = """u.userid IN (SELECT user2_id FROM friendship WHERE user1_id = %(me)s
                             UNION ALL SELECT user1_id FROM friendship WHERE user2_id = %(me)s)"""

_PEOPLE_FROM = """
    FROM users u
    LEFT JOIN city c ON c.city_code = u.city_code
    LEFT JOIN neighborhood n ON n.postal_code = u.postal_code AND n.city_code = u.city_code
    WHERE NOT u.is_restricted AND u.userid <> %(me)s
      AND {NOT_BLOCKED}
      AND (u.searchable OR {IS_FRIEND})
      AND u.userid IN (
            SELECT userid FROM users WHERE username ILIKE %(contains)s
            UNION
            SELECT uc.userid FROM city cc JOIN users uc ON uc.city_code = cc.city_code
             WHERE cc.city_name ILIKE %(contains)s
            UNION
            SELECT un.userid FROM neighborhood nn
              JOIN users un ON un.postal_code = nn.postal_code AND un.city_code = nn.city_code
             WHERE nn.area_name ILIKE %(contains)s)
""".replace('{NOT_BLOCKED}', not_blocked('u.userid')).replace('{IS_FRIEND}', _IS_FRIEND)

_GROUPS_FROM = """
    FROM grouptable g
    WHERE (NOT g.is_private OR EXISTS (SELECT 1 FROM user_group ug WHERE ug.group_id = g.group_id AND ug.userid = %(me)s))
      AND (g.group_name ILIKE %(contains)s OR g.description ILIKE %(contains)s)
"""


def _params(me, text, **extra):
    contains, prefix = like_pattern(text)
    return {'me': me, 'q': text, 'contains': contains, 'prefix': prefix, **extra}


def count_people(me, text):
    with db_cursor() as cur:
        cur.execute(f'SELECT COUNT(*) AS n {_PEOPLE_FROM}', _params(me, text))
        return cur.fetchone()['n']


def search_people(me, text, limit, offset):
    """Exact username first, then names that start with the text, then the rest, A to Z."""
    with db_cursor() as cur:
        cur.execute(f"""
            SELECT u.userid, u.username, (u.avatar_data IS NOT NULL) AS has_avatar, c.city_name, n.area_name,
                   EXISTS (SELECT 1 FROM friendship f
                           WHERE f.user1_id = LEAST(%(me)s, u.userid) AND f.user2_id = GREATEST(%(me)s, u.userid)) AS is_friend
            {_PEOPLE_FROM}
            ORDER BY (LOWER(u.username) = LOWER(%(q)s)) DESC, (u.username ILIKE %(prefix)s) DESC,
                     LOWER(u.username), u.userid
            LIMIT %(limit)s OFFSET %(offset)s""", _params(me, text, limit=limit, offset=offset))
        return cur.fetchall()


def count_groups(me, text):
    with db_cursor() as cur:
        cur.execute(f'SELECT COUNT(*) AS n {_GROUPS_FROM}', _params(me, text))
        return cur.fetchone()['n']


def search_groups(me, text, limit, offset):
    with db_cursor() as cur:
        cur.execute(f"""
            SELECT g.group_id, g.group_name, g.description, g.is_private,
                   (SELECT COUNT(*) FROM user_group ug WHERE ug.group_id = g.group_id) AS member_count,
                   (SELECT ug.role FROM user_group ug WHERE ug.group_id = g.group_id AND ug.userid = %(me)s) AS my_role
            {_GROUPS_FROM}
            ORDER BY (LOWER(g.group_name) = LOWER(%(q)s)) DESC, (g.group_name ILIKE %(prefix)s) DESC,
                     member_count DESC, LOWER(g.group_name), g.group_id
            LIMIT %(limit)s OFFSET %(offset)s""", _params(me, text, limit=limit, offset=offset))
        return cur.fetchall()