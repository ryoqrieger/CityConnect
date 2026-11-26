"""
Database access for CityConnect (raw psycopg2, no ORM).

Two things live here and nothing else:

* connect_db()  - open a connection to the database in DATABASE_URL.
* db_cursor()   - context manager that opens a connection, hands you a cursor
                  that returns rows as dicts, then commits/rolls back and ALWAYS
                  closes the connection (no leaked connections on errors).

Usage:
    with db_cursor() as cur:                    # read-only
        cur.execute("SELECT * FROM users WHERE userid = %s", (user_id,))
        user = cur.fetchone()

    with db_cursor(commit=True) as cur:         # write
        cur.execute("UPDATE users SET bio = %s WHERE userid = %s", (bio, uid))

Always pass values as the second argument of execute(). Never build SQL with
f-strings or % formatting.
"""
from contextlib import contextmanager

import psycopg2
from django.conf import settings
from psycopg2.extras import RealDictCursor

from apps.core.components import DB_CONNECT_TIMEOUT


def connect_db():
    """Return a new psycopg2 connection to the Neon/PostgreSQL database."""
    return psycopg2.connect(
        settings.DATABASE_URL,
        connect_timeout=DB_CONNECT_TIMEOUT,
    )


@contextmanager
def db_cursor(commit=False):
    """Yield a dict-row cursor; commit on success if asked, roll back on error."""
    conn = connect_db()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            yield cursor
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()