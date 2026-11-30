import logging

from django.contrib import messages
from django.shortcuts import redirect
from django.views.decorators.http import require_POST

from apps.accounts.auth import safe_next_url
from apps.core.decorators import login_required_custom
from apps.social import repository

logger = logging.getLogger(__name__)

SEND_MESSAGES = {
    'self': (messages.error, 'You cannot send a friend request to yourself.'),
    'missing': (messages.error, 'That person could not be found.'),
    'restricted': (messages.error, 'You cannot send a request to that account.'),
    'friends': (messages.info, 'You are already friends.'),
    'pending': (messages.info, 'A friend request between you two is already waiting.'),
}


@login_required_custom
@require_POST
def send_request(request, user_id):
    try:
        outcome, username = repository.send_request(request.current_user['userid'], user_id)
    except Exception:
        logger.exception('Could not send the friend request')
        messages.error(request, 'Something went wrong. Please try again.')
    else:
        if outcome == 'sent':
            messages.success(request, f'Friend request sent to {username}.')
        else:
            level, text = SEND_MESSAGES[outcome]
            level(request, text)
    return redirect(safe_next_url(request, 'accounts:similar_interests'))