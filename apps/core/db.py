"""
Database access for CityConnect (raw psycopg2, no ORM).

What lives here:

* connect_db()      - open a connection to the database in DATABASE_URL.
* db_cursor()       - context manager that hands you a cursor that returns rows as dicts.
* begin_request() / end_request()
                    - used ONLY by RequestConnectionMiddleware. While a web request is
                      running, every db_cursor() call shares ONE connection instead of
                      opening a new one each time. Opening a connection to a remote
                      database (TLS handshake + login) is the slowest part of a click,
                      so one per request instead of 2 to 5 makes every page faster.

Usage (unchanged):
    with db_cursor() as cur:                    # read-only
        cur.execute("SELECT * FROM users WHERE userid = %s", (user_id,))
        user = cur.fetchone()

    with db_cursor(commit=True) as cur:         # write
        cur.execute("UPDATE users SET bio = %s WHERE userid = %s", (bio, uid))

Always pass values as the second argument of execute(). Never build SQL with
f-strings or % formatting.

Rules that keep this safe:

* Outside a web request (management commands, tests that call the repository
  directly, scripts) nothing changes: every db_cursor() call opens its own
  connection and closes it at the end.
* Inside a request the connection is opened lazily (a request that never touches
  the database never connects) and is closed by the middleware when the response
  is finished, even if the view crashed.
* commit=True commits, an error rolls back, exactly as before. After an error the
  connection is clean again, so the next query in the same request just works.
* A db_cursor() opened INSIDE another db_cursor() (nested) gets its own separate
  connection, so it keeps the independent commit/rollback it always had.
"""
import contextvars
import logging
from contextlib import contextmanager

import psycopg2
from django.conf import settings
from psycopg2.extras import RealDictCursor

from apps.core.components import DB_CONNECT_TIMEOUT

logger = logging.getLogger(__name__)


def connect_db():
    """Return a new psycopg2 connection to the Neon/PostgreSQL database."""
    return psycopg2.connect(
        settings.DATABASE_URL,
        connect_timeout=DB_CONNECT_TIMEOUT,
    )


class RequestConnection:
    """The one connection a single web request shares. Opened on first use."""

    def __init__(self):
        self.conn = None
        self.depth = 0  # how many db_cursor() blocks are open right now

    def get(self):
        if self.conn is None or self.conn.closed:
            self.conn = connect_db()
        return self.conn

    def close(self):
        conn, self.conn = self.conn, None
        if conn is not None and not conn.closed:
            try:
                conn.close()  # anything not committed is rolled back by the server
            except Exception:
                logger.exception('Could not close the request database connection')


_current = contextvars.ContextVar('cityconnect_request_connection', default=None)


def begin_request():
    """Start sharing one connection. Returns a token for end_request()."""
    return _current.set(RequestConnection())


def end_request(token):
    """Close the shared connection (if one was opened) and stop sharing."""
    scope = _current.get()
    try:
        if scope is not None:
            scope.close()
    finally:
        _current.reset(token)


@contextmanager
def _own_connection(commit):
    """The classic behaviour: a private connection for this one block."""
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


@contextmanager
def _shared_connection(scope, commit):
    """Use the request's connection. The connection stays open for the next query."""
    conn = scope.get()
    scope.depth += 1
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            yield cursor
        if commit:
            conn.commit()
    except Exception:
        try:
            conn.rollback()  # leave the connection clean for the next query
        except Exception:
            logger.exception('Rollback failed; the request connection will be reopened')
            scope.close()
        raise
    finally:
        scope.depth -= 1


@contextmanager
def db_cursor(commit=False):
    """Yield a dict-row cursor; commit on success if asked, roll back on error."""
    scope = _current.get()
    if scope is None or scope.depth > 0:
        # no web request running, or this block sits inside another one (nested)
        manager = _own_connection(commit)
    else:
        manager = _shared_connection(scope, commit)
    with manager as cursor:
        yield cursor