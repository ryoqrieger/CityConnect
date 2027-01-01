"""
Test runner for CityConnect.

CityConnect has no Django models, so Django's usual "create a throwaway test database from
the models" step does not apply. Instead this runner empties the test database and rebuilds
it from schema/schema.sql (plus Django's session and cache tables).
"""
from django.contrib.auth.hashers import PBKDF2PasswordHasher
from django.test import override_settings
from django.test.runner import DiscoverRunner

from apps.core import monitoring
from apps.core.testdb import assert_test_database, prepare_database


class FastPBKDF2PasswordHasher(PBKDF2PasswordHasher):
    """Same algorithm as production, far fewer rounds: hashing is the slowest part of a test."""
    iterations = 1000


class CityConnectRunner(DiscoverRunner):
    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        monitoring.stop()  # test errors are on purpose: never report them, even with SENTRY_DSN in .env
        # Fast password hashing, and plain static-file URLs (the production storage needs
        # `collectstatic` to have been run, which a test run should not depend on).
        self._overrides = override_settings(
            PASSWORD_HASHERS=['tests.runner.FastPBKDF2PasswordHasher'],
            STORAGES={'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
                      'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
        self._overrides.enable()

    def teardown_test_environment(self, **kwargs):
        self._overrides.disable()
        super().teardown_test_environment(**kwargs)

    def setup_databases(self, **kwargs):
        assert_test_database()
        prepare_database()
        return []

    def teardown_databases(self, old_config, **kwargs):
        pass  # the test database is simply rebuilt at the start of the next run