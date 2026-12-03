import logging

from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST, require_safe

from apps.accounts.auth import safe_next_url
from apps.core.components import NOTIFICATIONS_PER_PAGE
from apps.core.decorators import login_required_custom
from apps.core.utils import paginate, parse_page
from apps.notifications import repository

logger = logging.getLogger(__name__)

GENERIC_ERROR = 'Something went wrong. Please try again in a moment.'


def _internal(url):
    """Stored links are our own pages; refuse anything that could leave the site."""
    return bool(url) and url.startswith('/') and not url.startswith('//')


@login_required_custom
@require_safe
def notification_list(request):
    me = request.current_user['userid']
    try:
        pager = paginate(repository.count_all(me), parse_page(request), NOTIFICATIONS_PER_PAGE)
        rows = repository.list_page(me, pager.per_page, pager.offset)
    except Exception:
        logger.exception('Could not load notifications')
        messages.error(request, 'Could not load your notifications. Please try again.')
        return redirect('accounts:dashboard')
    return render(request, 'notifications/list.html', {'rows': rows, 'pager': pager, 'next_url': request.get_full_path()})


@login_required_custom
@require_POST
def open_notification(request, notification_id):
    """Mark one as read and go to the page it is about."""
    try:
        url = repository.open_notification(request.current_user['userid'], notification_id)
    except Exception:
        logger.exception('Could not open the notification')
        messages.error(request, GENERIC_ERROR)
        return redirect('notifications:list')
    if url is None:
        messages.info(request, 'That notification no longer exists.')
        return redirect('notifications:list')
    return redirect(url if _internal(url) else 'notifications:list')


@login_required_custom
@require_POST
def read_all(request):
    try:
        count = repository.mark_all_read(request.current_user['userid'])
    except Exception:
        logger.exception('Could not mark notifications as read')
        messages.error(request, GENERIC_ERROR)
    else:
        messages.success(request, 'All notifications marked as read.' if count else 'You have no unread notifications.')
    return redirect(safe_next_url(request, 'notifications:list'))


@login_required_custom
@require_POST
def delete(request, notification_id):
    try:
        done = repository.delete(request.current_user['userid'], notification_id)
    except Exception:
        logger.exception('Could not delete the notification')
        messages.error(request, GENERIC_ERROR)
    else:
        if done:
            messages.success(request, 'Notification deleted.')
        else:
            messages.info(request, 'That notification no longer exists.')
    return redirect(safe_next_url(request, 'notifications:list'))


@login_required_custom
@require_POST
def clear_read(request):
    try:
        count = repository.delete_read(request.current_user['userid'])
    except Exception:
        logger.exception('Could not clear notifications')
        messages.error(request, GENERIC_ERROR)
    else:
        messages.success(request, f'{count} read notification{"s" if count != 1 else ""} deleted.' if count
                         else 'There are no read notifications to delete.')
    return redirect('notifications:list')