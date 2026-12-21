import logging

from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_safe

from apps.accounts.auth import safe_next_url
from apps.adminpanel import activity, moderation, repository
from apps.core.components import (ADMIN_ACTION_RATE_MAX, ADMIN_ACTION_RATE_WINDOW, ADMIN_REASON_MAX,
                                  ADMIN_RECENT_SHOWN, ADMIN_ROWS_PER_PAGE, ADMIN_SEARCH_MAX,
                                  ADMIN_USERS_PER_PAGE)
from apps.core.decorators import admin_required
from apps.core.ratelimit import hit_fixed_window
from apps.core.utils import local_now, paginate, parse_page, querystring_without_page
from apps.notifications.services import notify, notify_many
from apps.reports import repository as reports_repository
from apps.reports.forms import ReviewForm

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
        recent = activity.list_log('', 'all', ADMIN_RECENT_SHOWN, 0)
    except Exception:
        logger.exception('Could not load the admin dashboard')
        messages.error(request, GENERIC_ERROR)
        stats, signups, recent = None, [], []
    return render(request, 'adminpanel/dashboard.html', {
        'section': 'dashboard', 'stats': stats, 'signups': signups, 'recent': recent,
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
                    activity.record(me, request.current_user['username'], activity.USER_ACTION_NAMES[action],
                                    'user', user_id, target['username'])
                    messages.success(request, success.format(name=target['username']))
                    if action == 'restrict':
                        _close_reports(request, 'user', user_id, 'The account was restricted.')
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


# --- Moderation: groups, events, posts, comments, ratings ----------------------
LIST_TEXT = {
    'groups': ('Groups', 'Search group names'),
    'events': ('Events', 'Search event names'),
    'posts': ('Posts', 'Search post text or author'),
    'comments': ('Comments', 'Search comment text or author'),
    'ratings': ('Ratings', 'Search people or comment text'),
}


@require_safe
@admin_required
def content_list(request, kind):
    title, placeholder = LIST_TEXT[kind]
    q = request.GET.get('q', '').strip()[:ADMIN_SEARCH_MAX]
    allowed = moderation.FILTERS[kind]
    flt = request.GET.get('filter', allowed[0] if allowed else '')
    if allowed and flt not in allowed:
        flt = allowed[0]
    now = local_now()
    count, lister = moderation.LISTERS[kind]
    try:
        pager = paginate(count(q, flt, now), parse_page(request), ADMIN_ROWS_PER_PAGE)
        rows = lister(q, flt, now, pager.per_page, pager.offset)
    except Exception:
        logger.exception('Could not load the admin %s list', kind)
        messages.error(request, GENERIC_ERROR)
        return redirect('adminpanel:dashboard')
    return render(request, f'adminpanel/{kind}.html', {
        'section': kind, 'kind': kind, 'title': title, 'placeholder': placeholder, 'rows': rows,
        'pager': pager, 'q': q, 'filter': flt, 'filters': allowed,
        'querystring': querystring_without_page(request), 'next_url': request.get_full_path(),
    })


def _describe(kind, obj):
    """(heading, what happens, [(label, value), ...]) for the confirmation page."""
    if kind == 'groups':
        return (f'Delete the group "{obj["group_name"]}"?',
                'The group is deleted for good together with its posts, comments, memberships and events.',
                [('Members', obj['members']), ('Posts', obj['posts']), ('Events', obj['events']),
                 ('Privacy', 'Private' if obj['is_private'] else 'Public')])
    if kind == 'events':
        return (f'Delete the event "{obj["event_name"]}"?',
                'The event and everyone\'s "I\'m going" are removed for good.',
                [('Group', obj['group_name']), ('When', f'{obj["event_date"]:%b %d, %Y} {obj["event_time"]:%H:%M}'),
                 ('Going', obj['going'])])
    if kind == 'posts':
        return ('Delete this post?', 'The post and all of its comments are removed for good.',
                [('Author', obj['username']), ('Group', obj['group_name']), ('Comments', obj['comments']),
                 ('Text', obj['content'])])
    if kind == 'comments':
        return ('Delete this comment?', 'The comment is removed for good.',
                [('Author', obj['username']), ('Group', obj['group_name']), ('Text', obj['content'])])
    return ('Remove this rating?', 'The rating is removed for good. The person can rate again later.',
            [('From', obj['rater']), ('About', obj['ratee']), ('Stars', obj['rating']),
             ('Comment', obj['comments'] or '–')])


def _log_label(kind, target_id, label):
    """How the removed item is named in the activity log."""
    if kind in ('posts', 'comments'):
        return f'{kind[:-1].capitalize()} #{target_id} in {label}'
    if kind == 'ratings':
        return f'Rating of {label}'
    return label


def _delete_flow(request, kind, obj, remove, target_id):
    """Shared confirm + delete + notify steps for every kind of content."""
    me = request.current_user['userid']
    back = safe_next_url(request, None) or None
    heading, consequence, lines = _describe(kind, obj)
    needs_name = obj['group_name'] if kind == 'groups' else ''
    context = {
        'section': kind, 'heading': heading, 'consequence': consequence, 'lines': lines,
        'needs_name': needs_name, 'reason_max': ADMIN_REASON_MAX, 'next_url': back or '',
        'cancel_url': back or reverse(f'adminpanel:{kind}'),
    }
    if request.method == 'POST':
        reason = request.POST.get('reason', '').strip()[:ADMIN_REASON_MAX]
        if not hit_fixed_window('admin_action', me, ADMIN_ACTION_RATE_MAX, ADMIN_ACTION_RATE_WINDOW):
            messages.error(request, 'You are doing that too fast. Please wait a moment.')
        elif needs_name and request.POST.get('confirm_name', '').strip() != needs_name:
            messages.error(request, 'The name did not match, so nothing was deleted.')
            return render(request, 'adminpanel/content_confirm.html', context)
        else:
            try:
                removed = remove()
            except Exception:
                logger.exception('Admin could not delete %s', kind)
                messages.error(request, GENERIC_ERROR)
            else:
                if removed is None:
                    messages.info(request, 'That was already removed.')
                else:
                    logger.info('Admin %s deleted a %s: %s', me, kind, removed['label'])
                    activity.record(me, request.current_user['username'], f'delete_{kind[:-1]}', kind[:-1],
                                    target_id, _log_label(kind, target_id, removed['label']), reason)
                    notify_many('content_removed', [o for o in removed['owner_ids'] if o != me],
                                kind=kind[:-1], label=removed['label'], group_id=removed.get('group_id'),
                                ratee_id=removed.get('ratee_id'), reason=reason)
                    messages.success(request, f'The {kind[:-1]} was deleted.')
                    if kind != 'ratings':
                        _close_reports(request, kind[:-1], target_id, 'The content was removed.')
        return redirect(back or f'adminpanel:{kind}')
    return render(request, 'adminpanel/content_confirm.html', context)


@require_http_methods(['GET', 'POST'])
@admin_required
def content_delete(request, kind, pk):
    getters = {'groups': (moderation.get_group, moderation.delete_group),
               'events': (moderation.get_event, moderation.delete_event),
               'posts': (moderation.get_post, moderation.delete_post),
               'comments': (moderation.get_comment, moderation.delete_comment)}
    if kind not in getters:
        raise Http404('No such kind')
    get, delete = getters[kind]
    try:
        obj = get(pk)
    except Exception:
        logger.exception('Could not load the %s', kind)
        messages.error(request, GENERIC_ERROR)
        return redirect(f'adminpanel:{kind}')
    if obj is None:
        raise Http404('Gone')
    return _delete_flow(request, kind, obj, lambda: delete(pk), pk)


@require_http_methods(['GET', 'POST'])
@admin_required
def rating_delete(request, rater_id, ratee_id):
    try:
        obj = moderation.get_rating(rater_id, ratee_id)
    except Exception:
        logger.exception('Could not load the rating')
        messages.error(request, GENERIC_ERROR)
        return redirect('adminpanel:ratings')
    if obj is None:
        raise Http404('Gone')
    return _delete_flow(request, 'ratings', obj, lambda: moderation.delete_rating(rater_id, ratee_id), ratee_id)


@require_safe
@admin_required
def activity_log(request):
    q = request.GET.get('q', '').strip()[:ADMIN_SEARCH_MAX]
    flt = request.GET.get('filter', 'all')
    if flt not in activity.TARGET_TYPES:
        flt = 'all'
    try:
        pager = paginate(activity.count_log(q, flt), parse_page(request), ADMIN_ROWS_PER_PAGE)
        rows = activity.list_log(q, flt, pager.per_page, pager.offset)
    except Exception:
        logger.exception('Could not load the admin activity log')
        messages.error(request, GENERIC_ERROR)
        return redirect('adminpanel:dashboard')
    return render(request, 'adminpanel/activity.html', {
        'section': 'activity', 'title': 'Activity', 'placeholder': 'Search admin, item or reason',
        'rows': rows, 'pager': pager, 'q': q, 'filter': flt, 'filters': activity.TARGET_TYPES,
        'querystring': querystring_without_page(request),
    })


# --- Reports ----------------------------------------------------------------------
REPORT_DELETE_KIND = {'post': 'posts', 'comment': 'comments', 'group': 'groups', 'event': 'events'}
DECISIONS = {'resolve': ('resolved', 'resolve_report', 'The report was resolved.'),
             'dismiss': ('dismissed', 'dismiss_report', 'The report was dismissed.')}


def _log_report(request, report_id, kind, label, action, note):
    activity.record(request.current_user['userid'], request.current_user['username'], action, 'report', report_id,
                    f'Report #{report_id}: {kind} "{label}"'[:150], note)


def _tell_reporter(me, row, outcome):
    """The reporter gets a short thank-you. Never says who decided or why."""
    if row['reporter_id'] is not None and row['reporter_id'] != me:
        notify('report_reviewed', row['reporter_id'], label=row['target_label'], outcome=outcome)


def _close_reports(request, kind, target_id, note):
    """An admin acted on the thing itself, so every open report about it is finished. Never breaks the action."""
    me = request.current_user['userid']
    try:
        closed = reports_repository.resolve_open_for_target(kind, target_id, me, request.current_user['username'], note)
    except Exception:
        logger.exception('Could not close the reports about a %s', kind)
        return
    for row in closed:
        _log_report(request, row['report_id'], row['target_type'], row['target_label'], 'resolve_report', note)
        _tell_reporter(me, row, 'resolved')


@require_safe
@admin_required
def reports(request):
    q = request.GET.get('q', '').strip()[:ADMIN_SEARCH_MAX]
    status = request.GET.get('status', 'open')
    if status not in reports_repository.STATUS_FILTERS:
        status = 'open'
    kind = request.GET.get('kind', 'all')
    if kind not in reports_repository.KIND_FILTERS:
        kind = 'all'
    try:
        pager = paginate(reports_repository.count_reports(q, status, kind), parse_page(request), ADMIN_ROWS_PER_PAGE)
        rows = reports_repository.list_reports(q, status, kind, pager.per_page, pager.offset)
    except Exception:
        logger.exception('Could not load the reports')
        messages.error(request, GENERIC_ERROR)
        return redirect('adminpanel:dashboard')
    return render(request, 'adminpanel/reports.html', {
        'section': 'reports', 'rows': rows, 'pager': pager, 'q': q, 'status': status, 'kind': kind,
        'statuses': reports_repository.STATUS_FILTERS, 'kinds': reports_repository.KIND_FILTERS,
        'querystring': querystring_without_page(request)})


@require_http_methods(['GET', 'POST'])
@admin_required
def report_detail(request, report_id):
    me = request.current_user['userid']
    try:
        report = reports_repository.get_report(report_id)
    except Exception:
        logger.exception('Could not load the report')
        messages.error(request, GENERIC_ERROR)
        return redirect('adminpanel:reports')
    if report is None:
        raise Http404('No such report')

    form = ReviewForm()
    if request.method == 'POST':
        form = ReviewForm(request.POST)
        decision = DECISIONS.get(request.POST.get('decision', ''))
        if decision is None:
            raise Http404('No such decision')
        status, action, success = decision
        if not form.is_valid():
            pass
        elif not hit_fixed_window('admin_action', me, ADMIN_ACTION_RATE_MAX, ADMIN_ACTION_RATE_WINDOW):
            messages.error(request, 'You are doing that too fast. Please wait a moment.')
        else:
            note = form.cleaned_data['note'].strip()
            try:
                closed = reports_repository.review_report(report_id, me, request.current_user['username'], status, note)
            except Exception:
                logger.exception('Could not close the report')
                messages.error(request, GENERIC_ERROR)
            else:
                if closed is None:
                    messages.info(request, 'Someone already closed this report.')
                else:
                    logger.info('Admin %s: %s report %s', me, status, report_id)
                    _log_report(request, report_id, report['target_type'], report['target_label'], action, note)
                    _tell_reporter(me, closed, status)
                    messages.success(request, success)
                return redirect('adminpanel:reports')
    here = request.get_full_path()
    return render(request, 'adminpanel/report_detail.html', {
        'section': 'reports', 'report': report, 'form': form, 'here': here,
        'delete_kind': REPORT_DELETE_KIND.get(report['target_type'])})