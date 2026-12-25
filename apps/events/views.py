import logging

from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from apps.accounts import repository as accounts_repository
from apps.accounts.auth import safe_next_url
from apps.core.components import (EVENT_ATTENDEES_SHOWN, EVENT_CREATE_RATE_MAX, EVENT_CREATE_RATE_WINDOW,
                                  EVENTS_PER_PAGE)
from apps.core.decorators import login_required_custom
from apps.core.ratelimit import hit_fixed_window
from apps.core.utils import local_now, paginate, parse_page, querystring_without_page
from apps.events import repository
from apps.events.calendar_file import build_ics
from apps.events.forms import EventForm
from apps.notifications.services import notify_many

logger = logging.getLogger(__name__)

TAB_ORDER = ('upcoming', 'going', 'groups', 'past')
GENERIC_ERROR = 'Something went wrong. Please try again.'


def _visible_event(me, event_id):
    """The event, or 404. Events of private groups do not exist for people outside the group."""
    event = repository.get_event(me, local_now(), event_id)
    if event is None or (event['is_private'] and event['my_role'] is None):
        raise Http404('No such event')
    return event


def _can_manage(event, me):
    return event['creator_id'] == me or event['my_role'] == 'admin'


@login_required_custom
@require_safe
def event_list(request):
    me = request.current_user['userid']
    tab = request.GET.get('tab') if request.GET.get('tab') in TAB_ORDER else 'upcoming'
    city = int(request.GET['city']) if request.GET.get('city', '').isdigit() else None
    now = local_now()
    try:
        pager = paginate(repository.count_events(me, now, tab, city), parse_page(request), EVENTS_PER_PAGE)
        rows = repository.list_events(me, now, tab, city, pager.per_page, pager.offset)
        cities = accounts_repository.get_cities()
        admin_groups = repository.my_admin_groups(me)
    except Exception:
        logger.exception('Could not load events')
        messages.error(request, 'Could not load events. Please try again.')
        return redirect('accounts:dashboard')
    return render(request, 'events/list.html', {
        'rows': rows, 'pager': pager, 'tab': tab, 'city_code': city, 'cities': cities,
        'admin_groups': admin_groups, 'querystring': querystring_without_page(request)})


@login_required_custom
@require_safe
def detail(request, event_id):
    me = request.current_user['userid']
    try:
        event = _visible_event(me, event_id)
        attendees = repository.list_attendees(event_id, EVENT_ATTENDEES_SHOWN)
        waiting, my_place = repository.waitlist_info(me, event_id)
    except Http404:
        raise
    except Exception:
        logger.exception('Could not load the event')
        messages.error(request, 'Could not load that event. Please try again.')
        return redirect('events:list')
    full = event['capacity'] is not None and event['going_count'] >= event['capacity']
    return render(request, 'events/detail.html', {
        'event': event, 'attendees': attendees, 'more_attendees': max(event['going_count'] - len(attendees), 0),
        'can_manage': _can_manage(event, me), 'is_member': event['my_role'] is not None,
        'is_full': full, 'waiting': waiting, 'my_place': my_place, 'next_url': request.get_full_path()})


def _form_page(request, form, group_name, event=None):
    return render(request, 'events/form.html', {'form': form, 'group_name': group_name, 'event': event})


@login_required_custom
@require_http_methods(['GET', 'POST'])
def create(request, group_id):
    me = request.current_user['userid']
    try:
        group = repository.get_group_for_admin(me, group_id)
    except Exception:
        logger.exception('Could not open the create-event page')
        messages.error(request, GENERIC_ERROR)
        return redirect('events:list')
    if group is None:
        messages.error(request, 'Only group admins can create events for a group.')
        return redirect('events:list')
    if request.method == 'POST':
        form = EventForm(request.POST)
        if form.is_valid():
            if not hit_fixed_window('event_create', str(me), EVENT_CREATE_RATE_MAX, EVENT_CREATE_RATE_WINDOW):
                form.add_error(None, 'You are creating events too fast. Please wait a few minutes.')
            else:
                try:
                    data = form.to_data()
                    event_id = repository.create_event(me, group_id, data)
                    if event_id is None:
                        messages.error(request, 'Only group admins can create events for a group.')
                        return redirect('events:list')
                    notify_many('event_created', repository.group_member_ids(group_id, me),
                                group_name=group['group_name'], event_name=data['name'], event_id=event_id)
                except Exception:
                    logger.exception('Could not create the event')
                    form.add_error(None, GENERIC_ERROR)
                else:
                    messages.success(request, 'Event created. Group members have been notified.')
                    return redirect('events:detail', event_id=event_id)
        return _form_page(request, form, group['group_name'])
    return _form_page(request, EventForm(), group['group_name'])


@login_required_custom
@require_http_methods(['GET', 'POST'])
def edit(request, event_id):
    me = request.current_user['userid']
    try:
        event = _visible_event(me, event_id)
    except Http404:
        raise
    except Exception:
        logger.exception('Could not open the edit-event page')
        messages.error(request, GENERIC_ERROR)
        return redirect('events:list')
    if not _can_manage(event, me):
        messages.error(request, 'Only the event creator or a group admin can edit this event.')
        return redirect('events:detail', event_id=event_id)
    if event['is_past']:
        messages.info(request, 'Past events cannot be edited.')
        return redirect('events:detail', event_id=event_id)
    if request.method == 'POST':
        form = EventForm(request.POST)
        if form.is_valid():
            try:
                promoted = []
                outcome = repository.update_event(me, local_now(), event_id, form.to_data(), promoted)
            except Exception:
                logger.exception('Could not update the event')
                form.add_error(None, GENERIC_ERROR)
            else:
                if outcome == 'updated':
                    _tell_promoted(promoted, event_id, form.to_data()['name'])
                    messages.success(request, 'Event updated.')
                    return redirect('events:detail', event_id=event_id)
                if outcome == 'capacity_low':
                    form.add_error('capacity', 'More people are already going than this number of places.')
                else:
                    messages.error(request, 'That event can no longer be edited.')
                    return redirect('events:detail', event_id=event_id)
        return _form_page(request, form, event['group_name'], event)
    initial = {'event_name': event['event_name'], 'event_description': event['event_description'],
               'event_date': event['event_date'], 'event_time': event['event_time'],
               'city': event['city_code'], 'neighborhood': event['postal_code'], 'capacity': event['capacity']}
    return _form_page(request, EventForm(initial=initial), event['group_name'], event)


@login_required_custom
@require_POST
def delete(request, event_id):
    try:
        outcome = repository.delete_event(request.current_user['userid'], event_id)
    except Exception:
        logger.exception('Could not delete the event')
        messages.error(request, GENERIC_ERROR)
        return redirect('events:detail', event_id=event_id)
    if outcome == 'deleted':
        messages.success(request, 'Event deleted.')
        return redirect('events:list')
    if outcome == 'forbidden':
        messages.error(request, 'Only the event creator or a group admin can delete this event.')
        return redirect('events:detail', event_id=event_id)
    messages.info(request, 'That event no longer exists.')
    return redirect('events:list')


JOIN_MESSAGES = {
    'joined': (messages.success, 'You are going. See you there!'),
    'already': (messages.info, 'You are already going.'),
    'full': (messages.error, 'Sorry, this event is full.'),
    'past': (messages.error, 'This event has already taken place.'),
    'not_member': (messages.error, 'Join the group to take part in its events.'),
    'missing': (messages.info, 'That event no longer exists.'),
}
LEAVE_MESSAGES = {
    'left': (messages.success, 'You are no longer going.'),
    'not_going': (messages.info, 'You were not going to this event.'),
    'past': (messages.error, 'This event has already taken place.'),
    'missing': (messages.info, 'That event no longer exists.'),
}


def _tell_promoted(user_ids, event_id, event_name):
    """People who just got a place from the waitlist hear about it (never breaks the action itself)."""
    if user_ids:
        notify_many('waitlist_promoted', user_ids, event_id=event_id, event_name=event_name)


def _rsvp(request, event_id, action, outcomes):
    try:
        outcome = action(request.current_user['userid'], local_now(), event_id)
    except Exception:
        logger.exception('RSVP failed')
        messages.error(request, GENERIC_ERROR)
    else:
        level, text = outcomes[outcome]
        level(request, text)
    return redirect(safe_next_url(request, 'events:list'))


@login_required_custom
@require_POST
def join(request, event_id):
    return _rsvp(request, event_id, repository.join_event, JOIN_MESSAGES)


@login_required_custom
@require_POST
def leave(request, event_id):
    me = request.current_user['userid']
    promoted = []
    try:
        event = repository.get_event(me, local_now(), event_id)
        outcome = repository.leave_event(me, local_now(), event_id, promoted)
    except Exception:
        logger.exception('Leaving the event failed')
        messages.error(request, GENERIC_ERROR)
        return redirect(safe_next_url(request, 'events:list'))
    level, text = LEAVE_MESSAGES[outcome]
    level(request, text)
    if outcome == 'left':
        _tell_promoted(promoted, event_id, event['event_name'])
    return redirect(safe_next_url(request, 'events:list'))


WAITLIST_MESSAGES = {
    'waitlisted': (messages.success, 'You are on the waitlist. We will tell you if a place opens up.'),
    'waiting': (messages.info, 'You are already on the waitlist.'),
    'already': (messages.info, 'You are already going.'),
    'not_full': (messages.info, 'There is a free place now, so you can join the event directly.'),
    'past': (messages.error, 'This event has already taken place.'),
    'not_member': (messages.error, 'Join the group to take part in its events.'),
    'missing': (messages.info, 'That event no longer exists.'),
}
LEAVE_WAITLIST_MESSAGES = {
    'left': (messages.success, 'You are off the waitlist.'),
    'not_waiting': (messages.info, 'You were not on the waitlist.'),
    'missing': (messages.info, 'That event no longer exists.'),
}


@login_required_custom
@require_POST
def join_waitlist(request, event_id):
    me = request.current_user['userid']
    try:
        _visible_event(me, event_id)
        outcome = repository.join_waitlist(me, local_now(), event_id)
    except Http404:
        raise
    except Exception:
        logger.exception('Joining the waitlist failed')
        messages.error(request, GENERIC_ERROR)
        return redirect(safe_next_url(request, 'events:list'))
    level, text = WAITLIST_MESSAGES[outcome]
    level(request, text)
    return redirect(safe_next_url(request, 'events:list'))


@login_required_custom
@require_POST
def leave_waitlist(request, event_id):
    try:
        outcome = repository.leave_waitlist(request.current_user['userid'], event_id)
    except Exception:
        logger.exception('Leaving the waitlist failed')
        messages.error(request, GENERIC_ERROR)
        return redirect(safe_next_url(request, 'events:list'))
    level, text = LEAVE_WAITLIST_MESSAGES[outcome]
    level(request, text)
    return redirect(safe_next_url(request, 'events:list'))


@login_required_custom
@require_safe
def calendar(request, event_id):
    """Read-only: the event as a .ics file, for anyone who can see the event."""
    try:
        event = _visible_event(request.current_user['userid'], event_id)
    except Http404:
        raise
    except Exception:
        logger.exception('Could not build the calendar file')
        messages.error(request, GENERIC_ERROR)
        return redirect('events:list')
    body = build_ics(event, request.build_absolute_uri(reverse('events:detail', args=[event_id])))
    response = HttpResponse(body, content_type='text/calendar; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="cityconnect-event-{event_id}.ics"'
    response['Cache-Control'] = 'no-store'
    return response