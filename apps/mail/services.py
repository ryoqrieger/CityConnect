"""Mail rules in one place: who may write to whom, and what a reply looks like."""
from apps.accounts.privacy import mail_policy_for
from apps.core.blocking import is_blocked_between
from apps.core.components import MAIL_RATE_MAX, MAIL_RATE_WINDOW, MAIL_SUBJECT_MAX
from apps.core.ratelimit import hit_fixed_window
from apps.mail import repository
from apps.notifications.services import notify


class MailError(Exception):
    """A refusal whose text is safe to show. `field` is the form field it belongs to, if any."""

    def __init__(self, message, field=None):
        super().__init__(message)
        self.field = field


def send(me, sender_name, to_username, subject, body):
    """Send a mail to a friend and notify them. Returns (mail_id, recipient username) or raises MailError."""
    recipient = repository.find_user_by_username(to_username)
    if recipient is None:
        raise MailError('No one has that username.', 'to')
    if recipient['userid'] == me:
        raise MailError('You cannot send mail to yourself.', 'to')
    if is_blocked_between(me, recipient['userid']):
        raise MailError('You cannot send mail to this account.', 'to')   # the same words as a restricted account
    is_friend = repository.are_friends(me, recipient['userid'])
    if not is_friend:
        raise MailError('You can only send mail to your friends.', 'to')
    if recipient['is_restricted']:
        raise MailError('You cannot send mail to this account.', 'to')
    if not mail_policy_for(recipient['mail_from']).can_mail(is_friend):
        raise MailError('This person is not taking mail right now.', 'to')
    if not hit_fixed_window('mail_send', str(me), MAIL_RATE_MAX, MAIL_RATE_WINDOW):
        raise MailError('You are sending mail too fast. Please wait a minute.')
    mail_id = repository.send_mail(me, recipient['userid'], subject, body)
    notify('new_mail', recipient['userid'], sender_name=sender_name, subject=subject, mail_id=mail_id)
    return mail_id, recipient['username']


def reply_subject(subject):
    if subject.lower().startswith('re:'):
        return subject
    return ('Re: ' + subject)[:MAIL_SUBJECT_MAX]