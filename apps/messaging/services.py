"""Chat rules in one place: who may talk, what may be sent, how a message looks."""
from django.utils import timezone

from apps.core.components import (MESSAGE_MAX_LENGTH, MESSAGE_RATE_MAX, MESSAGE_RATE_WINDOW,
                                  MESSAGES_PER_PAGE)
from apps.core.ratelimit import hit_fixed_window
from apps.messaging import repository


class ChatError(Exception):
    """A refusal with a message that is safe to show, and an HTTP status."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


def get_chat_peer(me, other_id):
    """The friend I may chat with, or ChatError."""
    if other_id == me:
        raise ChatError('You cannot message yourself.', 400)
    peer = repository.get_peer(other_id)
    if peer is None:
        raise ChatError('That person could not be found.', 404)
    if not repository.are_friends(me, other_id):
        raise ChatError('You can only message your friends.', 403)
    return peer


def serialize(row, me):
    sent_at = timezone.localtime(row['sent_at'])
    return {
        'id': row['message_id'],
        'mine': row['sender_id'] == me,
        'content': row['content'],
        'time': sent_at.strftime('%b %-d, %H:%M'),
    }


def clean_content(raw):
    content = (raw or '').strip()
    if not content:
        raise ChatError('Please type a message.')
    if len(content) > MESSAGE_MAX_LENGTH:
        raise ChatError(f'Messages can have at most {MESSAGE_MAX_LENGTH} characters.')
    return content


def send(me, other_id, raw_content):
    peer = get_chat_peer(me, other_id)
    if peer['is_restricted']:
        raise ChatError('You cannot message this account.', 403)
    content = clean_content(raw_content)
    if not hit_fixed_window('chat_send', str(me), MESSAGE_RATE_MAX, MESSAGE_RATE_WINDOW):
        raise ChatError('You are sending messages too fast. Please wait a few seconds.', 429)
    return serialize(repository.send_message(me, other_id, content), me)


def open_chat(me, other_id):
    """Newest page of messages, marked as read. Returns (peer, messages, has_older, newly_read)."""
    peer = get_chat_peer(me, other_id)
    rows, has_older = repository.fetch_latest(me, other_id, MESSAGES_PER_PAGE)
    newly_read = repository.mark_read(me, other_id)
    return peer, [serialize(r, me) for r in rows], has_older, newly_read


def older(me, other_id, before_id):
    get_chat_peer(me, other_id)
    rows, has_older = repository.fetch_latest(me, other_id, MESSAGES_PER_PAGE, before_id)
    return [serialize(r, me) for r in rows], has_older


def poll(me, other_id, after_id):
    """New messages since after_id; what the other person sent is marked read."""
    get_chat_peer(me, other_id)
    rows = repository.fetch_after(me, other_id, after_id)
    if any(r['sender_id'] != me for r in rows):
        repository.mark_read(me, other_id)
    return [serialize(r, me) for r in rows], repository.unread_total(me)