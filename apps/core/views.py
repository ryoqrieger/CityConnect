import logging

from django.contrib import messages
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_safe

from apps.core import search as search_repository
from apps.core.components import (SEARCH_GROUPS_PER_PAGE, SEARCH_MAX_LENGTH, SEARCH_MIN_LENGTH,
                                  SEARCH_PEOPLE_PER_PAGE, SEARCH_PREVIEW, SEARCH_RATE_MAX, SEARCH_RATE_WINDOW)
from apps.core.decorators import login_required_custom
from apps.core.ratelimit import hit_fixed_window
from apps.core.utils import paginate, parse_page, querystring_without_page

logger = logging.getLogger(__name__)

SEARCH_TYPES = ('all', 'people', 'groups')


def health(request):
    """Tiny liveness check: confirms Django is up (does not touch the database)."""
    return HttpResponse('ok', content_type='text/plain')


@require_safe
def badges(request):
    """
    The three sidebar counts as JSON, for static/js/badges.js. The counts were already read with the
    signed-in person (one query), so this adds no database work. Visitors get 401 so the script stops.
    """
    user = request.current_user
    if user is None:
        response = JsonResponse({'error': 'signed out'}, status=401)
    else:
        response = JsonResponse({'mail': user['unread_mail'], 'notifications': user['unread_notifications'],
                                 'requests': user['pending_requests']})
    response['Cache-Control'] = 'no-store'
    return response


@require_safe
def home(request):
    if request.current_user:
        return redirect('accounts:dashboard')
    return render(request, 'core/home.html')


@require_safe
def about(request):
    return render(request, 'core/about.html')


@login_required_custom
@require_safe
def search(request):
    """Find people (username, neighborhood, city) and groups (name, description)."""
    me = request.current_user['userid']
    text = ' '.join(request.GET.get('q', '').split())[:SEARCH_MAX_LENGTH]
    kind = request.GET.get('type') if request.GET.get('type') in SEARCH_TYPES else 'all'
    context = {'q': text, 'kind': kind, 'too_short': False, 'searched': False}
    if not text:
        return render(request, 'core/search.html', context)
    if len(text) < SEARCH_MIN_LENGTH:
        context['too_short'] = True
        return render(request, 'core/search.html', context)
    if not hit_fixed_window('search', str(me), SEARCH_RATE_MAX, SEARCH_RATE_WINDOW):
        messages.error(request, 'You are searching too fast. Please wait a moment.')
        return render(request, 'core/search.html', context)
    try:
        people_total = search_repository.count_people(me, text)
        groups_total = search_repository.count_groups(me, text)
        context.update(searched=True, people_total=people_total, groups_total=groups_total,
                       querystring=querystring_without_page(request))
        if kind == 'people':
            context['people_pager'] = pager = paginate(people_total, parse_page(request), SEARCH_PEOPLE_PER_PAGE)
            context['people'] = search_repository.search_people(me, text, pager.per_page, pager.offset)
        elif kind == 'groups':
            context['groups_pager'] = pager = paginate(groups_total, parse_page(request), SEARCH_GROUPS_PER_PAGE)
            context['groups'] = search_repository.search_groups(me, text, pager.per_page, pager.offset)
        else:
            context['people'] = search_repository.search_people(me, text, SEARCH_PREVIEW, 0)
            context['groups'] = search_repository.search_groups(me, text, SEARCH_PREVIEW, 0)
    except Exception:
        logger.exception('Search failed')
        messages.error(request, 'Search is not available right now. Please try again.')
        context['searched'] = False
    return render(request, 'core/search.html', context)


def csrf_failure(request, reason=''):
    """Shown when a form is sent without a valid security token (for example an expired page)."""
    return render(request, '403.html', {'csrf_problem': True}, status=403)