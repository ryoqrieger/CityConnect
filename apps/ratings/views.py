import logging

from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts import repository as accounts_repository
from apps.core.components import RATING_RATE_MAX, RATING_RATE_WINDOW
from apps.core.decorators import login_required_custom
from apps.core.ratelimit import hit_fixed_window
from apps.core.utils import local_now
from apps.ratings import repository
from apps.ratings.forms import RatingForm

logger = logging.getLogger(__name__)

GENERIC_ERROR = 'Something went wrong. Please try again.'
BLOCKED = {
    'self': 'You cannot rate yourself.',
    'restricted': 'You cannot rate that account.',
    'not_eligible': 'You can rate friends and people you have attended an event with.',
}


@login_required_custom
@require_http_methods(['GET', 'POST'])
def rate(request, user_id):
    me = request.current_user['userid']
    try:
        person = accounts_repository.get_profile(user_id)
        if person is None:
            raise Http404('No such user')
        blocker = repository.rating_blocker(me, user_id, local_now())
        existing = repository.get_my_rating(me, user_id) if blocker is None else None
    except Http404:
        raise
    except Exception:
        logger.exception('Could not open the rating page')
        messages.error(request, GENERIC_ERROR)
        return redirect('accounts:dashboard')
    if blocker == 'blocked':
        raise Http404('No such user')       # same as the profile page: a block makes the person look absent
    if blocker:
        messages.error(request, BLOCKED[blocker])
        return redirect('accounts:user_profile', user_id=user_id)

    if request.method == 'POST':
        form = RatingForm(request.POST)
        if form.is_valid():
            if not hit_fixed_window('rating', str(me), RATING_RATE_MAX, RATING_RATE_WINDOW):
                form.add_error(None, 'You are rating too fast. Please try again later.')
            else:
                try:
                    outcome = repository.save_rating(me, user_id, int(form.cleaned_data['rating']),
                                                     form.cleaned_data['comments'].strip())
                except Exception:
                    logger.exception('Could not save the rating')
                    form.add_error(None, GENERIC_ERROR)
                else:
                    messages.success(request, 'Rating saved.' if outcome == 'created' else 'Rating updated.')
                    return redirect('accounts:user_profile', user_id=user_id)
    else:
        form = RatingForm(initial={'rating': str(existing['rating']), 'comments': existing['comments']} if existing else None)
    return render(request, 'ratings/rate.html', {'form': form, 'person': person, 'editing': existing is not None})


@login_required_custom
@require_POST
def remove(request, user_id):
    try:
        done = repository.delete_rating(request.current_user['userid'], user_id)
    except Exception:
        logger.exception('Could not remove the rating')
        messages.error(request, GENERIC_ERROR)
    else:
        if done:
            messages.success(request, 'Your rating was removed.')
        else:
            messages.info(request, 'You had not rated that person.')
    return redirect('accounts:user_profile', user_id=user_id)