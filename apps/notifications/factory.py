"""
Factory pattern for notifications.

Features never write notification text themselves. They ask the factory for a
notification of a given type and it builds the right one:

    notification = notification_factory.create('new_mail', recipient_id, sender_name='ria', ...)

Each type has its own small "creator" class that knows its wording and link.
A new type is one new class plus one `register` line; nothing else changes.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass

from django.urls import reverse

from apps.core.components import NOTIFICATION_SUBJECT_SHOWN


@dataclass(frozen=True)
class Notification:
    """What gets stored: who gets it, its type, the text and the page it opens."""
    recipient_id: int
    notif_type: str
    message: str
    url: str


class NotificationCreator(ABC):
    """Builds one kind of notification."""
    notif_type = ''

    @abstractmethod
    def create(self, recipient_id, **details):
        """Return a Notification. Raises KeyError when a needed detail is missing."""

    def _build(self, recipient_id, message, url):
        return Notification(recipient_id, self.notif_type, message, url)


class FriendRequestCreator(NotificationCreator):
    notif_type = 'friend_request'

    def create(self, recipient_id, **details):
        return self._build(recipient_id, f'{details["sender_name"]} sent you a friend request.',
                           reverse('social:manage_requests'))


class RequestAcceptedCreator(NotificationCreator):
    notif_type = 'request_accepted'

    def create(self, recipient_id, **details):
        return self._build(recipient_id, f'{details["friend_name"]} accepted your friend request.',
                           reverse('accounts:user_profile', args=[details['friend_id']]))


class NewMailCreator(NotificationCreator):
    notif_type = 'new_mail'

    def create(self, recipient_id, **details):
        subject = details['subject']
        if len(subject) > NOTIFICATION_SUBJECT_SHOWN:
            subject = subject[:NOTIFICATION_SUBJECT_SHOWN].rstrip() + '…'
        return self._build(recipient_id, f'New mail from {details["sender_name"]}: {subject}',
                           reverse('mail:read', args=[details['mail_id']]))


class EventCreatedCreator(NotificationCreator):
    notif_type = 'event_created'

    def create(self, recipient_id, **details):
        return self._build(recipient_id, f'New event in {details["group_name"]}: {details["event_name"]}',
                           reverse('events:detail', args=[details['event_id']]))


class ContentRemovedCreator(NotificationCreator):
    """Tells a person that an administrator removed something of theirs."""
    notif_type = 'content_removed'

    def create(self, recipient_id, **details):
        kind, label = details['kind'], details['label']
        if kind == 'group':
            text, url = f'An administrator deleted your group "{label}".', reverse('groups:list')
        elif kind == 'event':
            text, url = f'An administrator deleted your event "{label}".', reverse('events:list')
        elif kind == 'post':
            text = f'An administrator removed your post in "{label}".'
            url = reverse('groups:detail', args=[details['group_id']])
        elif kind == 'comment':
            text = f'An administrator removed your comment in "{label}".'
            url = reverse('groups:detail', args=[details['group_id']])
        elif kind == 'rating':
            text = f'An administrator removed your rating of {label}.'
            url = reverse('accounts:user_profile', args=[details['ratee_id']])
        else:
            raise KeyError(kind)
        reason = (details.get('reason') or '').strip()
        if reason:
            text += f' Reason: {reason}'
        return self._build(recipient_id, text, url)


class EventReminderCreator(NotificationCreator):
    """Reminds a person that an event they are going to starts soon."""
    notif_type = 'event_reminder'

    def create(self, recipient_id, **details):
        label = details['event_name']
        if len(label) > NOTIFICATION_SUBJECT_SHOWN:
            label = label[:NOTIFICATION_SUBJECT_SHOWN].rstrip() + '…'
        return self._build(recipient_id, f'Reminder: "{label}" starts {details["when"]}.',
                           reverse('events:detail', args=[details['event_id']]))


class WaitlistPromotedCreator(NotificationCreator):
    """Tells a person that a place opened up at a full event and they now have it."""
    notif_type = 'waitlist_promoted'

    def create(self, recipient_id, **details):
        label = details['event_name']
        if len(label) > NOTIFICATION_SUBJECT_SHOWN:
            label = label[:NOTIFICATION_SUBJECT_SHOWN].rstrip() + '…'
        return self._build(recipient_id, f'A place opened up: you are now going to "{label}".',
                           reverse('events:detail', args=[details['event_id']]))


class GroupAdminCreator(NotificationCreator):
    """Tells a person that they are now an admin of a group."""
    notif_type = 'group_admin'

    def create(self, recipient_id, **details):
        label = details['group_name']
        if len(label) > NOTIFICATION_SUBJECT_SHOWN:
            label = label[:NOTIFICATION_SUBJECT_SHOWN].rstrip() + '…'
        return self._build(recipient_id, f'You are now an admin of "{label}".',
                           reverse('groups:detail', args=[details['group_id']]))


class GroupInviteCreator(NotificationCreator):
    """Tells a person that a friend invited them to a private group."""
    notif_type = 'group_invite'

    def create(self, recipient_id, **details):
        label = details['group_name']
        if len(label) > NOTIFICATION_SUBJECT_SHOWN:
            label = label[:NOTIFICATION_SUBJECT_SHOWN].rstrip() + '…'
        return self._build(recipient_id, f'{details["inviter_name"]} invited you to join "{label}".',
                           reverse('groups:list'))


class EventCancelledCreator(NotificationCreator):
    """Tells people going to an event that it is gone because the person who organised it left CityConnect."""
    notif_type = 'event_cancelled'

    def create(self, recipient_id, **details):
        label = details['event_name']
        if len(label) > NOTIFICATION_SUBJECT_SHOWN:
            label = label[:NOTIFICATION_SUBJECT_SHOWN].rstrip() + '…'
        return self._build(recipient_id,
                           f'The event "{label}" was cancelled because its organiser left CityConnect.',
                           reverse('events:list'))


class ReportReviewedCreator(NotificationCreator):
    """Tells a reporter that an administrator has looked at their report (never says who or why)."""
    notif_type = 'report_reviewed'

    def create(self, recipient_id, **details):
        label = details['label']
        if len(label) > NOTIFICATION_SUBJECT_SHOWN:
            label = label[:NOTIFICATION_SUBJECT_SHOWN].rstrip() + '…'
        if details['outcome'] == 'resolved':
            text = f'An administrator reviewed your report about "{label}" and took action. Thank you.'
        else:
            text = f'An administrator reviewed your report about "{label}" and found nothing to act on. Thank you.'
        return self._build(recipient_id, text, reverse('notifications:list'))


class UnknownNotificationType(ValueError):
    pass


class NotificationFactory:
    def __init__(self):
        self._creators = {}

    def register(self, creator):
        self._creators[creator.notif_type] = creator

    @property
    def types(self):
        return tuple(self._creators)

    def create(self, notif_type, recipient_id, **details):
        try:
            creator = self._creators[notif_type]
        except KeyError:
            raise UnknownNotificationType(f'No creator registered for "{notif_type}".') from None
        return creator.create(recipient_id, **details)


notification_factory = NotificationFactory()
notification_factory.register(FriendRequestCreator())
notification_factory.register(RequestAcceptedCreator())
notification_factory.register(NewMailCreator())
notification_factory.register(EventCreatedCreator())
notification_factory.register(ContentRemovedCreator())
notification_factory.register(ReportReviewedCreator())
notification_factory.register(EventCancelledCreator())
notification_factory.register(EventReminderCreator())
notification_factory.register(WaitlistPromotedCreator())
notification_factory.register(GroupAdminCreator())
notification_factory.register(GroupInviteCreator())