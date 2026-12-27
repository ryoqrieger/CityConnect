"""Shared helpers for every test file."""
import functools

from django.contrib.auth.hashers import make_password
from django.test import Client, TestCase

from apps.core.components import DB_TABLES
from apps.core.db import db_cursor
from apps.core.testdb import assert_test_database

PASSWORD = 'Passw0rd!x'

# Reference data every test starts with (two cities, three neighborhoods, five interests).
CITY_A, CITY_B = 1, 2
NB_A, NB_A2, NB_B = 1000, 1001, 4000
INTERESTS = (1, 2, 3, 4, 5)


@functools.lru_cache(maxsize=1)
def _password_hash():
    return make_password(PASSWORD)


def q(sql, *params):
    """Run a SELECT and return all rows (as dicts)."""
    with db_cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def one(sql, *params):
    rows = q(sql, *params)
    return rows[0] if rows else None


def execute(sql, *params):
    """Run an INSERT / UPDATE / DELETE and commit it."""
    with db_cursor(commit=True) as cur:
        cur.execute(sql, params)


def reset_rate_limits():
    """Forget every rate-limit counter (a test that wants a fresh allowance in the middle of itself)."""
    execute('TRUNCATE rate_limit')


def apply_upgrades(*sql_texts):
    """Run upgrade files in order, then the newest upgrade files, so the shared test database ends up current
    (an older upgrade file would otherwise narrow rules, like the notification types, that later tests need)."""
    from pathlib import Path
    from django.conf import settings
    newest = [(Path(settings.BASE_DIR) / 'schema' / name).read_text(encoding='utf-8')
              for name in ('upgrade_sprint10.sql', 'upgrade_sprint11.sql')]
    with db_cursor(commit=True) as cur:
        for text in (*sql_texts, *newest):
            cur.execute(text)


def reset_database():
    """Empty every CityConnect table and load the reference data."""
    with db_cursor(commit=True) as cur:
        cur.execute('TRUNCATE ' + ', '.join(DB_TABLES) + ' RESTART IDENTITY CASCADE')
        cur.execute("INSERT INTO city VALUES (%s, 'Dhaka', 'Bangladesh'), (%s, 'Chattogram', 'Bangladesh')",
                    (CITY_A, CITY_B))
        cur.execute("""INSERT INTO neighborhood VALUES (%s, 'Gulshan', %s), (%s, 'Banani', %s), (%s, 'Pahartali', %s)""",
                    (NB_A, CITY_A, NB_A2, CITY_A, NB_B, CITY_B))
        cur.execute("""INSERT INTO interest (interest_name, category) VALUES
                       ('Sports','Active'), ('Programming','Tech'), ('Photography','Creative'),
                       ('Reading','Quiet'), ('Hiking','Active')""")


def make_user(username, *, email=None, city=CITY_A, neighborhood=NB_A, gender='Male', is_admin=False,
              is_restricted=False, interests=(), bio=''):
    """Insert a user (password = PASSWORD) and return {'userid', 'username', 'password'}."""
    with db_cursor(commit=True) as cur:
        cur.execute("""INSERT INTO users (username, email, gender, password, city_code, postal_code, bio,
                                          is_admin, is_restricted)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING userid""",
                    (username, email or f'{username}@example.com', gender, _password_hash(), city, neighborhood,
                     bio, is_admin, is_restricted))
        user_id = cur.fetchone()['userid']
        for interest_id in interests:
            cur.execute('INSERT INTO user_interest (userid, interest_id) VALUES (%s, %s)', (user_id, interest_id))
    return {'userid': user_id, 'username': username, 'password': PASSWORD}


def login(user):
    """Return a test Client that is signed in as `user` (goes through the real login page)."""
    client = Client()
    response = client.post('/login/', {'username': user['username'], 'password': user['password']})
    assert response.status_code == 302, f'login failed for {user["username"]}'
    return client


def befriend(a, b):
    low, high = sorted((a['userid'], b['userid']))
    execute('INSERT INTO friendship (user1_id, user2_id) VALUES (%s, %s)', low, high)


def are_friends(a, b):
    low, high = sorted((a['userid'], b['userid']))
    return one('SELECT 1 AS x FROM friendship WHERE user1_id = %s AND user2_id = %s', low, high) is not None


class DBTestCase(TestCase):
    """Base class: refuses to run on a non-test database and starts every test with clean tables."""
    databases = {'default'}

    @classmethod
    def setUpClass(cls):
        assert_test_database()
        super().setUpClass()

    def setUp(self):
        super().setUp()
        reset_database()


# --- Groups ---------------------------------------------------------------------
def make_group(name, *, private=False, creator=None, admins=(), members=(), interests=(), description='d'):
    """Insert a group. `admins` / `members` are users; the creator (if any) is also made an admin."""
    with db_cursor(commit=True) as cur:
        cur.execute("""INSERT INTO grouptable (group_name, description, created_by, is_private)
                       VALUES (%s, %s, %s, %s) RETURNING group_id""",
                    (name, description, creator['userid'] if creator else None, private))
        group_id = cur.fetchone()['group_id']
        admin_ids = [u['userid'] for u in ([creator] if creator else [])] + [u['userid'] for u in admins]
        for user_id in dict.fromkeys(admin_ids):
            cur.execute("INSERT INTO user_group (userid, group_id, role) VALUES (%s, %s, 'admin')", (user_id, group_id))
        for user in members:
            cur.execute("INSERT INTO user_group (userid, group_id, role) VALUES (%s, %s, 'member') "
                        "ON CONFLICT DO NOTHING", (user['userid'], group_id))
        for interest_id in interests:
            cur.execute('INSERT INTO group_interest (group_id, interest_id) VALUES (%s, %s)', (group_id, interest_id))
    return group_id


def role_in(user, group_id):
    row = one('SELECT role FROM user_group WHERE userid = %s AND group_id = %s', user['userid'], group_id)
    return row['role'] if row else None


def make_post(group_id, user, content='a post'):
    with db_cursor(commit=True) as cur:
        cur.execute('INSERT INTO grouppost (group_id, userid, content) VALUES (%s, %s, %s) RETURNING post_id',
                    (group_id, user['userid'], content))
        return cur.fetchone()['post_id']


def make_comment(post_id, user, content='a comment'):
    with db_cursor(commit=True) as cur:
        cur.execute('INSERT INTO groupcomment (post_id, userid, content) VALUES (%s, %s, %s) RETURNING comment_id',
                    (post_id, user['userid'], content))
        return cur.fetchone()['comment_id']


def make_mail(sender, receiver, subject='Hello', body='body', **columns):
    """Insert a mail; `columns` can set is_read, receiver_binned_at, sender_purged and so on."""
    names = ['sender_id', 'receiver_id', 'subject', 'body'] + list(columns)
    values = [sender['userid'], receiver['userid'], subject, body] + list(columns.values())
    with db_cursor(commit=True) as cur:
        cur.execute(f"INSERT INTO mail ({', '.join(names)}) VALUES ({', '.join(['%s'] * len(names))}) RETURNING mail_id",
                    values)
        return cur.fetchone()['mail_id']


# --- Events ---------------------------------------------------------------------
def make_event(group_id, creator, name='Meetup', *, days=3, capacity=None, going=()):
    """Insert an event `days` days from now (negative = in the past). The creator is marked as going."""
    from datetime import timedelta
    from apps.core.utils import local_now
    when = local_now() + timedelta(days=days)
    with db_cursor(commit=True) as cur:
        cur.execute("""INSERT INTO event (event_name, event_description, event_date, event_time, group_id, creator_id,
                                          capacity)
                       VALUES (%s, '', %s, '18:30', %s, %s, %s) RETURNING event_id""",
                    (name, when.date(), group_id, creator['userid'], capacity))
        event_id = cur.fetchone()['event_id']
        for user in [creator, *going]:
            cur.execute('INSERT INTO event_participation (userid, event_id) VALUES (%s, %s) ON CONFLICT DO NOTHING',
                        (user['userid'], event_id))
    return event_id