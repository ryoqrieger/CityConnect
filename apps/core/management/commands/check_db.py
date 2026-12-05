"""
python manage.py check_db

Confirms the database connection and prints a health report:
  * which database/server you are connected to (password hidden)
  * every CityConnect table with its row count
  * whether Django's session and cache tables exist
  * whether passwords are hashed
Exits with an error if something needed is missing, so it is safe to use in scripts.
"""
from urllib.parse import urlparse

from django.conf import settings
from django.contrib.auth.hashers import check_password
from django.core.management.base import BaseCommand, CommandError
from psycopg2 import sql

from apps.core.components import DB_TABLES, DJANGO_TABLES
from apps.core.db import db_cursor


def admins_with_demo_password():
    """Usernames of admins whose password is still the published demo one (username + 'pass')."""
    with db_cursor() as cur:
        cur.execute('SELECT username, password FROM users WHERE is_admin ORDER BY userid')
        return [row['username'] for row in cur.fetchall() if check_password(row['username'] + 'pass', row['password'])]


class Command(BaseCommand):
    help = 'Check the database connection, tables and demo data.'

    def handle(self, *args, **options):
        parsed = urlparse(settings.DATABASE_URL)
        is_local = parsed.hostname in ('localhost', '127.0.0.1', '::1')
        where = 'this computer (local PostgreSQL)' if is_local else 'a remote server (e.g. Neon)'
        self.stdout.write(f'Where:    {where}')
        self.stdout.write(f'Host:     {parsed.hostname}')
        self.stdout.write(f'Database: {parsed.path.lstrip("/")}')

        problems = []
        try:
            with db_cursor() as cur:
                cur.execute('SELECT version() AS v')
                self.stdout.write(f'Server:   {cur.fetchone()["v"].split(",")[0]}')
                self.stdout.write(self.style.SUCCESS('Connection: OK'))

                cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")
                existing = {row['table_name'] for row in cur.fetchall()}

                self.stdout.write('\nCityConnect tables')
                for table in DB_TABLES:
                    if table not in existing:
                        self.stdout.write(self.style.ERROR(f'  {table:22} MISSING'))
                        problems.append(table)
                        continue
                    cur.execute(sql.SQL('SELECT COUNT(*) AS n FROM {}').format(sql.Identifier(table)))
                    self.stdout.write(f'  {table:22} {cur.fetchone()["n"]:>7} rows')

                self.stdout.write('\nDjango tables')
                for table in DJANGO_TABLES:
                    if table in existing:
                        self.stdout.write(f'  {table:22} OK')
                    else:
                        fix = 'python manage.py migrate' if table == 'django_session' \
                            else 'python manage.py createcachetable'
                        self.stdout.write(self.style.ERROR(f'  {table:22} MISSING  -> run: {fix}'))
                        problems.append(table)

                if 'users' in existing:
                    cur.execute("""
                        SELECT COUNT(*) AS total,
                               COUNT(*) FILTER (WHERE LEFT(password, 7) = 'pbkdf2_') AS hashed,
                               COUNT(*) FILTER (WHERE is_admin) AS admins,
                               COUNT(*) FILTER (WHERE is_restricted) AS restricted
                        FROM users
                    """)
                    row = cur.fetchone()
                    self.stdout.write('\nUsers')
                    self.stdout.write(f'  hashed passwords: {row["hashed"]} of {row["total"]}')
                    self.stdout.write(f'  admins: {row["admins"]}   restricted: {row["restricted"]}')
                    if row['total'] and row['hashed'] != row['total']:
                        problems.append('plain-text passwords found')
                    risky = admins_with_demo_password() if row['admins'] else []
                    if risky:
                        self.stdout.write(self.style.WARNING(
                            f'  WARNING: {len(risky)} admin(s) still use the published demo password '
                            f'({", ".join(risky[:4])}{"..." if len(risky) > 4 else ""}). '
                            'On a public website change these passwords or remove their admin rights.'))
        except CommandError:
            raise
        except Exception as exc:
            raise CommandError(
                f'Could not connect or query the database: {exc}\n'
                'Check DATABASE_URL in your .env file.') from exc

        if 'users' in problems or any(t in problems for t in DB_TABLES):
            self.stdout.write(self.style.WARNING(
                '\nTables are missing. In the Neon SQL Editor run schema/schema.sql, '
                'then schema/dummy_data.sql (see the Sprint 0 guide).'))
        if problems:
            raise CommandError('check_db found problems: ' + ', '.join(problems))
        self.stdout.write(self.style.SUCCESS('\nAll good.'))