import logging

from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_safe

from apps.accounts.auth import safe_next_url
from apps.adminpanel import repository
from apps.core.components import (ADMIN_ACTION_RATE_MAX, ADMIN_ACTION_RATE_WINDOW, ADMIN_SEARCH_MAX,
                                  ADMIN_USERS_PER_PAGE)
from apps.core.decorators import admin_required
from apps.core.ratelimit import hit_fixed_window
from apps.core.utils import local_now, paginate, parse_page, querystring_without_page

logger = logging.getLogger(__name__)

GENERIC_ERROR = 'Something went wrong. Please try again.'

# action -> (button text, question, success text, who gets a warning line)
ACTION_TEXT = {
    'restrict': ('Restrict', 'Restrict {name}?',
                 '{name} is now restricted and cannot sign in.',
                 'They will be signed out at once and will not be able to sign in, be found in search, '
                 'receive mail or be rated until you lift the restriction.'),
    'unrestrict': ('Lift restriction', 'Lift the restriction on {name}?',
                   '{name} can sign in again.', 'They will be able to sign in and use CityConnect again.'),
    'make-admin': ('Make admin', 'Make {name} an administrator?',
                   '{name} is now an administrator.',
                   'Administrators can open this panel and moderate group posts and comments.'),
    'remove-admin': ('Remove admin rights', 'Remove admin rights from {name}?',
                     '{name} is no longer an administrator.',
                     'They keep their account but lose access to this panel.'),
}
OUTCOME_ERRORS = {
    'self': 'You cannot change your own account here.',
    'missing': 'That user no longer exists.',
    'is_admin': 'Remove admin rights first, then restrict this person.',
    'restricted': 'Lift the restriction first, then make this person an administrator.',
    'last_admin': 'CityConnect must always keep at least one administrator.',
}


@require_safe
@admin_required
def dashboard(request):
    today = local_now().date()
    try:
        stats = repository.get_stats(today)
        signups = repository.signups_per_day(today)
    except Exception:
        logger.exception('Could not load the admin dashboard')
        messages.error(request, GENERIC_ERROR)
        stats, signups = None, []
    return render(request, 'adminpanel/dashboard.html', {
        'section': 'dashboard', 'stats': stats, 'signups': signups,
        'signups_max': max([s['signups'] for s in signups] or [1]) or 1,
    })


@require_safe
@admin_required
def users(request):
    q = request.GET.get('q', '').strip()[:ADMIN_SEARCH_MAX]
    flt = request.GET.get('filter', 'all')
    if flt not in repository.USER_FILTERS:
        flt = 'all'
    today = local_now().date()
    try:
        pager = paginate(repository.count_users(q, flt, today), parse_page(request), ADMIN_USERS_PER_PAGE)
        rows = repository.list_users(q, flt, today, pager.per_page, pager.offset)
    except Exception:
        logger.exception('Could not load the admin user list')
        messages.error(request, GENERIC_ERROR)
        return redirect('adminpanel:dashboard')
    return render(request, 'adminpanel/users.html', {
        'section': 'users', 'rows': rows, 'pager': pager, 'q': q, 'filter': flt,
        'filters': repository.USER_FILTERS, 'querystring': querystring_without_page(request),
        'next_url': request.get_full_path(),
    })


@require_http_methods(['GET', 'POST'])
@admin_required
def user_action(request, user_id, action):
    if action not in ACTION_TEXT:
        raise Http404('No such action')
    me = request.current_user['userid']
    back = safe_next_url(request, None) or None
    try:
        target = repository.get_user(user_id)
    except Exception:
        logger.exception('Could not load the user')
        messages.error(request, GENERIC_ERROR)
        return redirect('adminpanel:users')
    if target is None:
        raise Http404('No such user')
    button, question, success, warning = ACTION_TEXT[action]

    if request.method == 'POST':
        if not hit_fixed_window('admin_action', me, ADMIN_ACTION_RATE_MAX, ADMIN_ACTION_RATE_WINDOW):
            messages.error(request, 'You are doing that too fast. Please wait a moment.')
        else:
            try:
                outcome = repository.apply_user_action(me, user_id, action)
            except Exception:
                logger.exception('Admin action failed')
                messages.error(request, GENERIC_ERROR)
            else:
                if outcome == 'done':
                    logger.info('Admin %s: %s on user %s', me, action, user_id)
                    messages.success(request, success.format(name=target['username']))
                elif outcome == 'unchanged':
                    messages.info(request, 'Nothing to change: it was already like that.')
                else:
                    messages.error(request, OUTCOME_ERRORS[outcome])
        return redirect(back or 'adminpanel:users')

    return render(request, 'adminpanel/user_confirm.html', {
        'section': 'users', 'target': target, 'action': action, 'button': button,
        'question': question.format(name=target['username']), 'warning': warning,
        'danger': action in ('restrict', 'remove-admin'), 'next_url': back or '',
    })