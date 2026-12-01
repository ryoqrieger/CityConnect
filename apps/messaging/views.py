import logging

from django.contrib import messages
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from apps.core.components import CHAT_POLL_SECONDS, FRIENDS_PER_PAGE, MESSAGE_MAX_LENGTH
from apps.core.decorators import login_required_custom
from apps.core.utils import paginate, parse_page
from apps.messaging import repository, services
from apps.messaging.services import ChatError
from apps.social import repository as social_repository

logger = logging.getLogger(__name__)


def _json_error(message, status):
    return JsonResponse({'error': message}, status=status)


def _wants_json(request):
    return 'application/json' in request.headers.get('Accept', '')


def _int_param(request, name):
    value = request.GET.get(name, '')
    return int(value) if value.isdigit() else None


@login_required_custom
@require_safe
def inbox(request):
    me = request.current_user['userid']
    try:
        pager = paginate(social_repository.count_friends(me), parse_page(request), FRIENDS_PER_PAGE)
        rows = repository.list_conversations(me, pager.per_page, pager.offset)
    except Exception:
        logger.exception('Could not load the inbox')
        messages.error(request, 'Could not load your messages. Please try again.')
        return redirect('accounts:dashboard')
    return render(request, 'messaging/inbox.html', {'rows': rows, 'pager': pager})


@login_required_custom
@require_http_methods(['GET', 'POST'])
def chat(request, user_id):
    """The conversation page. POST is the no-JavaScript way to send."""
    me = request.current_user['userid']
    if request.method == 'POST':
        try:
            services.send(me, user_id, request.POST.get('content'))
        except ChatError as error:
            messages.error(request, error.message)
        except Exception:
            logger.exception('Could not send the message')
            messages.error(request, 'Could not send your message. Please try again.')
        return redirect('messaging:chat', user_id=user_id)
    try:
        peer, rows, has_older, newly_read = services.open_chat(me, user_id)
    except ChatError as error:
        if error.status == 404:
            raise Http404(error.message) from None
        messages.error(request, error.message)
        return redirect('messaging:inbox')
    except Exception:
        logger.exception('Could not open the chat')
        messages.error(request, 'Could not open the chat. Please try again.')
        return redirect('messaging:inbox')

    # the sidebar badge was counted before these were marked read
    request.current_user['unread_messages'] = max(0, request.current_user['unread_messages'] - newly_read)
    return render(request, 'messaging/chat.html', {
        'peer': peer, 'chat_messages': rows, 'has_older': has_older,
        'last_id': rows[-1]['id'] if rows else 0, 'first_id': rows[0]['id'] if rows else 0,
        'poll_seconds': CHAT_POLL_SECONDS, 'max_length': MESSAGE_MAX_LENGTH,
    })


@login_required_custom
@require_POST
def send(request, user_id):
    try:
        message = services.send(request.current_user['userid'], user_id, request.POST.get('content'))
    except ChatError as error:
        return _json_error(error.message, error.status)
    except Exception:
        logger.exception('Could not send the message')
        return _json_error('Could not send your message. Please try again.', 500)
    return JsonResponse({'message': message}, status=201)


@login_required_custom
@require_safe
@never_cache
def poll(request, user_id):
    after = _int_param(request, 'after') or 0
    try:
        rows, unread = services.poll(request.current_user['userid'], user_id, after)
    except ChatError as error:
        return _json_error(error.message, error.status)
    except Exception:
        logger.exception('Chat poll failed')
        return _json_error('Could not check for new messages.', 500)
    return JsonResponse({'messages': rows, 'unread_total': unread})


@login_required_custom
@require_safe
@never_cache
def older(request, user_id):
    before = _int_param(request, 'before')
    if before is None:
        return _json_error('Missing "before".', 400)
    try:
        rows, has_older = services.older(request.current_user['userid'], user_id, before)
    except ChatError as error:
        return _json_error(error.message, error.status)
    except Exception:
        logger.exception('Could not load older messages')
        return _json_error('Could not load older messages.', 500)
    return JsonResponse({'messages': rows, 'has_older': has_older})