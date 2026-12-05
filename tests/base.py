"""Shared helpers for every test file."""
import functools

from django.contrib.auth.hashers import make_password
from django.core.cache import cache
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
        cache.clear()