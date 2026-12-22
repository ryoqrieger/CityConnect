"""
Privacy choices (Strategy pattern).

Each setting is a small family of classes that answer one question, so adding a new choice later
(for example "friends of friends") means adding one class and registering it; no view changes.
  * ProfileVisibility: may this viewer see the whole profile?
  * MailPolicy: may this sender write to this person?
Blocking is checked separately (apps/core/blocking.py) and always wins over these choices.
"""
from abc import ABC, abstractmethod

from apps.core.components import MAIL_FROM_CHOICES, PROFILE_VISIBILITY_CHOICES


class ProfileVisibility(ABC):
    value = ''
    label = ''

    @abstractmethod
    def can_view(self, is_friend):
        """True when a viewer who is (or is not) a friend may see the whole profile."""


class EveryoneVisibility(ProfileVisibility):
    value = 'everyone'
    label = 'Everyone on CityConnect'

    def can_view(self, is_friend):
        return True


class FriendsOnlyVisibility(ProfileVisibility):
    value = 'friends'
    label = 'My friends only'

    def can_view(self, is_friend):
        return is_friend


class MailPolicy(ABC):
    value = ''
    label = ''

    @abstractmethod
    def can_mail(self, is_friend):
        """True when a sender who is (or is not) a friend may write to this person."""


class FriendsMail(MailPolicy):
    value = 'friends'
    label = 'My friends'

    def can_mail(self, is_friend):
        return is_friend


class NoMail(MailPolicy):
    value = 'nobody'
    label = 'Nobody'

    def can_mail(self, is_friend):
        return False


VISIBILITY = {s.value: s for s in (EveryoneVisibility(), FriendsOnlyVisibility())}
MAIL_POLICIES = {s.value: s for s in (FriendsMail(), NoMail())}
assert tuple((k, v.label) for k, v in VISIBILITY.items()) == PROFILE_VISIBILITY_CHOICES
assert tuple((k, v.label) for k, v in MAIL_POLICIES.items()) == MAIL_FROM_CHOICES  # components.py and these classes must agree


def visibility_for(value):
    """An unknown value falls back to the safest rule (friends only)."""
    return VISIBILITY.get(value) or VISIBILITY['friends']


def mail_policy_for(value):
    return MAIL_POLICIES.get(value) or MAIL_POLICIES['nobody']


def profile_access(owner, viewer_id, viewer_is_admin, is_friend, blocked):
    """
    'ok' (show everything), 'limited' (name and photo only) or 'missing' (act as if it does not exist).
    `owner` is the profile row; the person looking at their own profile and administrators always see everything.
    """
    if owner['userid'] == viewer_id:
        return 'ok'
    if viewer_is_admin:
        return 'ok'
    if blocked:
        return 'missing'
    return 'ok' if visibility_for(owner['profile_visibility']).can_view(is_friend) else 'limited'