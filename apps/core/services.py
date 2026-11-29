"""
Shared services (Singleton pattern): one registry object for the whole process,
so the email service is built once and reused by every view.
"""
from apps.core.email_service import DjangoEmailAdapter, EmailService


class ServiceRegistry:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._email = None
        return cls._instance

    @property
    def email(self):
        if self._email is None:
            self._email = EmailService(DjangoEmailAdapter())
        return self._email


services = ServiceRegistry()