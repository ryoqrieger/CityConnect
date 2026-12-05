"""
Safety rails for the automated tests.

The tests wipe and rebuild every CityConnect table, so they must NEVER run against
your demo (or live) database. Everything that could touch a database first goes through
the checks in this file:

* is_test_database()   - the database name must contain the word "test".
* same_database()      - the test database must differ from DATABASE_URL.
* assert_test_database() - used by the test runner and by every test class.
* prepare_database()   - empties the test database and rebuilds it from schema/schema.sql.
"""
from pathlib import Path
from urllib.parse import unquote, urlparse

import psycopg2
from django.conf import settings
from django.core.management import call_command

SCHEMA_FILE = Path(settings.BASE_DIR) / 'schema' / 'schema.sql'


class UnsafeDatabase(Exception):
    """Raised when something tries to run the tests against a non-test database."""


def _parts(url):
    parsed = urlparse(url)
    return (parsed.hostname or '', parsed.port or 5432, unquote(parsed.path.lstrip('/')))


def database_name(url):
    return _parts(url)[2]


def is_test_database(url):
    return 'test' in database_name(url).lower()


def same_database(url_a, url_b):
    return _parts(url_a) == _parts(url_b)


def assert_test_database():
    """Stop immediately unless the database the app is connected to is a test database."""
    url = settings.DATABASE_URL
    if not is_test_database(url):
        raise UnsafeDatabase(
            f'Refusing to run: the database "{database_name(url)}" is not a test database '
            '(its name must contain "test"). Run the tests with: python manage.py run_tests')


def prepare_database():
    """Drop every table in the test database, then rebuild it from schema.sql."""
    assert_test_database()
    conn = psycopg2.connect(settings.DATABASE_URL)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            for (table,) in cur.fetchall():
                cur.execute(f'DROP TABLE IF EXISTS "{table}" CASCADE')
            cur.execute(SCHEMA_FILE.read_text(encoding='utf-8'))
    finally:
        conn.close()
    # Django's own tables (sessions) and the cache table that the rate limiter uses.
    call_command('migrate', verbosity=0, interactive=False)
    call_command('createcachetable', verbosity=0)