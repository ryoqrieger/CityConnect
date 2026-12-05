"""
python manage.py run_tests            run every test
python manage.py run_tests tests.test_social      run one file (or tests.test_social.ClassName)

Runs the automated tests against the separate database named in TEST_DATABASE_URL, never
against your demo data. Before anything runs it checks that:
  * TEST_DATABASE_URL exists in your .env,
  * it is a different database from DATABASE_URL,
  * its name contains the word "test",
  * the database can be reached.
"""
import os
import subprocess
import sys

import psycopg2
from decouple import UndefinedValueError, config
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.core.testdb import database_name, is_test_database, same_database


class Command(BaseCommand):
    help = 'Run the automated tests on the separate test database (TEST_DATABASE_URL).'

    def add_arguments(self, parser):
        parser.add_argument('labels', nargs='*', help='Optional: test module(s) to run, e.g. tests.test_social')

    def handle(self, *args, **options):
        try:
            test_url = config('TEST_DATABASE_URL')
        except UndefinedValueError as exc:
            raise CommandError(
                'TEST_DATABASE_URL is missing from your .env file.\n'
                'Create an empty database called cityconnect_test in pgAdmin, then add this line to .env:\n'
                '  TEST_DATABASE_URL=postgresql://postgres:YOUR_PASSWORD@localhost:5432/cityconnect_test') from exc
        if same_database(test_url, settings.DATABASE_URL):
            raise CommandError('TEST_DATABASE_URL points at the same database as DATABASE_URL. '
                               'The tests would erase your data, so they were not started.')
        if not is_test_database(test_url):
            raise CommandError(f'The database "{database_name(test_url)}" does not look like a test database '
                               '(its name must contain "test"), so the tests were not started.')
        try:
            psycopg2.connect(test_url, connect_timeout=10).close()
        except Exception as exc:
            raise CommandError(
                f'Could not connect to the test database "{database_name(test_url)}": {exc}\n'
                'Make sure it exists (pgAdmin -> Databases -> Create) and the password in '
                'TEST_DATABASE_URL is right.') from exc

        self.stdout.write(f'Running the tests on database "{database_name(test_url)}" (your demo data is not touched).\n')
        command = [sys.executable, 'manage.py', 'test', *(options['labels'] or ['tests']),
                   '--testrunner', 'tests.runner.CityConnectRunner', '--noinput',
                   f'--verbosity={options["verbosity"]}']
        env = {**os.environ, 'DATABASE_URL': test_url}
        result = subprocess.run(command, env=env, cwd=settings.BASE_DIR)
        if result.returncode:
            raise CommandError('Some tests failed. Read the messages above.')
        self.stdout.write(self.style.SUCCESS('\nAll tests passed.'))