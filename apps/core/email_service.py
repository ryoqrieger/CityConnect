"""
Email sending (Adapter pattern).

EmailAdapter is the small interface the app depends on. DjangoEmailAdapter is
the one real implementation (it uses whatever EMAIL_BACKEND the settings
choose). Swapping to another provider later means writing one new adapter;
no view or service changes.
"""
from abc import ABC, abstractmethod

from django.conf import settings
from django.core.mail import send_mail


class EmailAdapter(ABC):
    @abstractmethod
    def send(self, to_email, subject, body):
        """Send one plain-text email. Raise an exception if it fails."""


class DjangoEmailAdapter(EmailAdapter):
    def send(self, to_email, subject, body):
        send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [to_email], fail_silently=False)


class EmailService:
    """The emails CityConnect sends, written once, sent through any adapter."""

    def __init__(self, adapter):
        self.adapter = adapter

    def send_otp(self, to_email, username, code, minutes):
        self.adapter.send(
            to_email, 'Your CityConnect verification code',
            f'Hi {username},\n\n'
            f'Your CityConnect verification code is: {code}\n\n'
            f'It is valid for {minutes} minutes. If you did not try to create an account, '
            f'you can ignore this email.\n\n- CityConnect')

    def send_welcome(self, to_email, username):
        self.adapter.send(
            to_email, 'Welcome to CityConnect',
            f'Hi {username},\n\nYour account is ready. Find neighbors who share your '
            f'interests, make friends and join local events.\n\n- CityConnect')

    def send_password_reset(self, to_email, username, link, minutes):
        self.adapter.send(
            to_email, 'Reset your CityConnect password',
            f'Hi {username},\n\nUse this link to choose a new password:\n{link}\n\n'
            f'It works once and expires in {minutes} minutes. If you did not ask for this, '
            f'ignore this email; your password stays the same.\n\n- CityConnect')