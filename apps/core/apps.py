from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = 'apps.core'

    def ready(self):
        from django.conf import settings

        from apps.core import monitoring
        monitoring.start(settings.SENTRY_DSN)