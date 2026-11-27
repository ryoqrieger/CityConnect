from django.conf import settings
from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_safe

from apps.core.utils import paginate, parse_page


def health(request):
    """Tiny liveness check: confirms Django is up (does not touch the database)."""
    return HttpResponse('ok', content_type='text/plain')


@require_safe
def design_check(request):
    """
    TEMPORARY (removed in Sprint 1): shows every design-system component.
    Only available when DEBUG=True. Use ?as=guest|user|admin to preview the
    sidebar for each kind of visitor. Needs no database and no login.
    """
    if not settings.DEBUG:
        raise Http404

    mode = request.GET.get('as', 'guest')
    current_user = None
    if mode in ('user', 'admin'):
        current_user = {'userid': 0, 'username': 'demo_user', 'is_admin': mode == 'admin'}

    messages.success(request, 'Success message: your changes were saved.')
    messages.error(request, 'Error message: something went wrong.')

    return render(request, 'core/design_check.html', {
        'current_user': current_user,
        'unread_messages': 3,
        'unread_notifications': 5,
        'pager': paginate(95, parse_page(request), per_page=10),
    })