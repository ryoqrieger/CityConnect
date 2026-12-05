"""The guard rails that stop the tests from ever touching a real database."""
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase

from apps.core import testdb


class GuardTests(SimpleTestCase):
    def test_database_names_are_read_from_the_url(self):
        self.assertEqual(testdb.database_name('postgresql://u:p@localhost:5432/cityconnect_test'), 'cityconnect_test')

    def test_only_names_with_test_in_them_count_as_test_databases(self):
        self.assertTrue(testdb.is_test_database('postgresql://u:p@localhost/cityconnect_test'))
        self.assertTrue(testdb.is_test_database('postgresql://u:p@localhost/TEST_cityconnect'))
        self.assertFalse(testdb.is_test_database('postgresql://u:p@localhost/cityconnect'))
        self.assertFalse(testdb.is_test_database('postgresql://u:p@ep-x.neon.tech/neondb'))

    def test_same_database_ignores_passwords_and_users(self):
        a = 'postgresql://postgres:one@localhost:5432/cityconnect'
        self.assertTrue(testdb.same_database(a, 'postgresql://other:two@localhost/cityconnect'))
        self.assertFalse(testdb.same_database(a, 'postgresql://postgres:one@localhost:5432/cityconnect_test'))

    def test_the_guard_refuses_a_real_database(self):
        with self.settings(DATABASE_URL='postgresql://postgres:x@localhost:5432/cityconnect'):
            with self.assertRaises(testdb.UnsafeDatabase):
                testdb.assert_test_database()
            with self.assertRaises(testdb.UnsafeDatabase):
                testdb.prepare_database()

    def test_the_guard_accepts_a_test_database(self):
        with self.settings(DATABASE_URL='postgresql://postgres:x@localhost:5432/cityconnect_test'):
            testdb.assert_test_database()


class RunTestsCommandTests(SimpleTestCase):
    def run_command(self, test_url, main_url='postgresql://postgres:x@localhost:5432/cityconnect'):
        with self.settings(DATABASE_URL=main_url), \
                mock.patch('apps.core.management.commands.run_tests.config', return_value=test_url), \
                mock.patch('apps.core.management.commands.run_tests.subprocess.run') as run:
            call_command('run_tests')
        return run

    def test_refuses_the_demo_database_itself(self):
        with self.assertRaisesRegex(CommandError, 'same database'):
            self.run_command('postgresql://postgres:x@localhost:5432/cityconnect')

    def test_refuses_a_name_without_test_in_it(self):
        with self.assertRaisesRegex(CommandError, 'does not look like a test database'):
            self.run_command('postgresql://postgres:x@localhost:5432/anotherdb')

    def test_reports_a_missing_setting_in_plain_words(self):
        from decouple import UndefinedValueError
        with mock.patch('apps.core.management.commands.run_tests.config', side_effect=UndefinedValueError('x')):
            with self.assertRaisesRegex(CommandError, 'TEST_DATABASE_URL is missing'):
                call_command('run_tests')