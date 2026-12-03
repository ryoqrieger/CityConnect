import logging

from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST, require_safe

from apps.accounts.auth import safe_next_url
from apps.core.components import FRIENDS_PER_PAGE, REQUESTS_PER_PAGE
from apps.core.decorators import login_required_custom
from apps.core.utils import paginate, parse_page
from apps.notifications.services import notify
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
            notify('friend_request', user_id, sender_name=request.current_user['username'])
            messages.success(request, f'Friend request sent to {username}.')
        else:
            level, text = SEND_MESSAGES[outcome]
            level(request, text)
    return redirect(safe_next_url(request, 'accounts:similar_interests'))


# --- Respond to requests / friends --------------------------------------------
def _act(request, action, success, failure, fallback):
    """Run one POST action, flash the result and go back where the person came from."""
    try:
        result = action()
    except Exception:
        logger.exception('Friend action failed')
        messages.error(request, 'Something went wrong. Please try again.')
    else:
        if result:
            messages.success(request, success(result) if callable(success) else success)
        else:
            messages.info(request, failure)
    return redirect(safe_next_url(request, fallback))


@login_required_custom
@require_POST
def accept_request(request, request_id):
    me = request.current_user

    def accept():
        name = repository.accept_request(me['userid'], request_id)
        if name:
            sender_id = repository.get_request_sender(request_id)
            notify('request_accepted', sender_id, friend_name=me['username'], friend_id=me['userid'])
        return name

    return _act(request, accept,
                lambda name: f'You and {name} are now friends.',
                'That request is no longer available.', 'social:manage_requests')


@login_required_custom
@require_POST
def decline_request(request, request_id):
    return _act(request, lambda: repository.decline_request(request.current_user['userid'], request_id),
                'Request declined.', 'That request is no longer available.', 'social:manage_requests')


@login_required_custom
@require_POST
def cancel_request(request, request_id):
    return _act(request, lambda: repository.cancel_request(request.current_user['userid'], request_id),
                'Request cancelled.', 'That request is no longer available.', 'social:sent_requests')


@login_required_custom
@require_POST
def unfriend(request, user_id):
    return _act(request, lambda: repository.unfriend(request.current_user['userid'], user_id),
                'Friend removed.', 'You are not friends with that person.', 'social:friends')


@login_required_custom
@require_safe
def friends(request):
    me = request.current_user['userid']
    try:
        pager = paginate(repository.count_friends(me), parse_page(request), FRIENDS_PER_PAGE)
        rows = repository.list_friends(me, pager.per_page, pager.offset)
    except Exception:
        logger.exception('Could not load friends')
        messages.error(request, 'Could not load your friends. Please try again.')
        return redirect('accounts:dashboard')
    return render(request, 'social/friends.html', {
        'rows': rows, 'pager': pager, 'next_url': request.get_full_path(),
    })


def _requests_page(request, direction):
    me = request.current_user['userid']
    try:
        counts = repository.pending_counts(me)
        total = counts[direction]
        pager = paginate(total, parse_page(request), REQUESTS_PER_PAGE)
        rows = repository.list_requests(me, direction, pager.per_page, pager.offset)
    except Exception:
        logger.exception('Could not load requests')
        messages.error(request, 'Could not load your requests. Please try again.')
        return redirect('accounts:dashboard')
    return render(request, 'social/requests.html', {
        'direction': direction, 'rows': rows, 'pager': pager, 'counts': counts,
        'next_url': request.get_full_path(),
    })


@login_required_custom
@require_safe
def manage_requests(request):
    return _requests_page(request, 'received')


@login_required_custom
@require_safe
def sent_requests(request):
    return _requests_page(request, 'sent')