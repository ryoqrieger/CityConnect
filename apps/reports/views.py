import logging

from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from apps.accounts.auth import safe_next_url
from apps.core.components import REPORT_KINDS, REPORT_RATE_MAX, REPORT_RATE_WINDOW
from apps.core.decorators import login_required_custom
from apps.core.ratelimit import hit_fixed_window
from apps.reports import repository
from apps.reports.forms import ReportForm

logger = logging.getLogger(__name__)

GENERIC_ERROR = 'Something went wrong. Please try again.'
KIND_WORD = {'user': 'person', 'post': 'post', 'comment': 'comment', 'group': 'group', 'event': 'event'}


@login_required_custom
@require_http_methods(['GET', 'POST'])
def report(request, kind, target_id):
    if kind not in REPORT_KINDS:
        raise Http404('Nothing to report')
    me = request.current_user['userid']
    back = safe_next_url(request, None)
    try:
        info = repository.describe_target(kind, target_id, me)
    except Exception:
        logger.exception('Could not open the report page')
        messages.error(request, GENERIC_ERROR)
        return redirect(back or 'accounts:dashboard')
    if info is None:
        raise Http404('Nothing to report')
    if info['owner_id'] == me:
        messages.error(request, f'You cannot report your own {KIND_WORD[kind]}.')
        return redirect(back or 'accounts:dashboard')

    if request.method == 'POST':
        form = ReportForm(request.POST)
        if form.is_valid():
            outcome = _file(request, kind, target_id, info, form)
            if outcome:
                return redirect(back or 'accounts:dashboard')
    else:
        form = ReportForm()
    return render(request, 'reports/form.html', {
        'form': form, 'kind': kind, 'word': KIND_WORD[kind], 'info': info, 'next_url': back or ''})


def _file(request, kind, target_id, info, form):
    """Store the report. True when the person is done (reported, or had already reported); False to show the form again."""
    me = request.current_user['userid']
    try:
        if repository.has_open_report(me, kind, target_id):
            messages.info(request, 'You already reported this. An administrator will look at it.')
            return True
        if not hit_fixed_window('report', str(me), REPORT_RATE_MAX, REPORT_RATE_WINDOW):
            form.add_error(None, 'You have sent a lot of reports today. Please try again tomorrow.')
            return False
        report_id = repository.create_report(me, request.current_user['username'], kind, target_id, info,
                                             form.cleaned_data['reason'], form.cleaned_data['details'].strip())
    except Exception:
        logger.exception('Could not save the report')
        form.add_error(None, GENERIC_ERROR)
        return False
    if report_id is None:
        messages.info(request, 'You already reported this. An administrator will look at it.')
    else:
        logger.info('User %s reported a %s (%s)', me, kind, target_id)
        messages.success(request, 'Thank you. An administrator will look at your report.')
    return True