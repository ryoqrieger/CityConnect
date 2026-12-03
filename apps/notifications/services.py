"""The one function other apps call to notify someone."""
import logging

from apps.notifications import repository
from apps.notifications.factory import notification_factory

logger = logging.getLogger(__name__)


def notify(notif_type, recipient_id, **details):
    """
    Build the notification with the factory and store it.
    A failed notification must never break the action that caused it
    (a mail is still sent, a request is still accepted), so errors are only logged.
    Returns True when it was stored.
    """
    try:
        repository.insert(notification_factory.create(notif_type, recipient_id, **details))
    except Exception:
        logger.exception('Could not create a "%s" notification', notif_type)
        return False
    return True