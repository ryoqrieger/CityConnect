import logging

from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from apps.accounts import repository as accounts_repository
from apps.accounts.auth import safe_next_url
from apps.core.components import (GROUP_EVENTS_SHOWN, GROUP_INVITE_RATE_MAX, GROUP_INVITE_RATE_WINDOW,
                                  GROUP_MEMBERS_SHOWN, GROUP_WRITE_RATE_MAX, GROUP_WRITE_RATE_WINDOW,
                                  GROUPS_PER_PAGE, MEMBERS_PER_PAGE, POSTS_PER_PAGE)
from apps.core.decorators import login_required_custom
from apps.core.ratelimit import hit_fixed_window
from apps.core.utils import local_now, paginate, parse_page, querystring_without_page
from apps.events import repository as events_repository
from apps.groups import invitations, repository
from apps.groups.forms import CommentForm, GroupForm, MemberAddForm, PostForm
from apps.notifications.services import notify

logger = logging.getLogger(__name__)

TABS = ('discover', 'mine')
GENERIC_ERROR = 'Something went wrong. Please try again.'


def _visible_group(group_id, me):
    """The group, or 404. A private group does not exist for people outside it."""
    group = repository.get_group(group_id, me)
    if group is None or (group['is_private'] and group['my_role'] is None):
        raise Http404('No such group')
    return group


@login_required_custom
@require_safe
def group_list(request):
    me = request.current_user['userid']
    tab = request.GET.get('tab') if request.GET.get('tab') in TABS else 'discover'
    interest_id = int(request.GET['interest']) if request.GET.get('interest', '').isdigit() else None
    try:
        pager = paginate(repository.count_groups(me, tab, interest_id), parse_page(request), GROUPS_PER_PAGE)
        rows = repository.list_groups(me, tab, interest_id, pager.per_page, pager.offset)
        invites = invitations.for_user(me)
        interests = accounts_repository.get_interests()
    except Exception:
        logger.exception('Could not load groups')
        messages.error(request, 'Could not load groups. Please try again.')
        return redirect('accounts:dashboard')
    return render(request, 'groups/list.html', {
        'rows': rows, 'pager': pager, 'tab': tab, 'interest_id': interest_id, 'interests': interests,
        'querystring': querystring_without_page(request), 'invites': invites,
    })


@login_required_custom
@require_http_methods(['GET', 'POST'])
def create(request):
    try:
        form = GroupForm(request.POST if request.method == 'POST' else None)
        valid = request.method == 'POST' and form.is_valid()
    except Exception:
        logger.exception('Could not open the create-group page')
        messages.error(request, GENERIC_ERROR)
        return redirect('groups:list')
    if valid:
        data = form.cleaned_data
        try:
            group_id = repository.create_group(
                request.current_user['userid'], data['group_name'], data['description'],
                data['is_private'], [int(i) for i in data['interests']])
        except Exception:
            logger.exception('Could not create the group')
            form.add_error(None, GENERIC_ERROR)
        else:
            messages.success(request, 'Your group was created. You are its admin.')
            return redirect('groups:detail', group_id=group_id)
    return render(request, 'groups/create.html', {'form': form})


@login_required_custom
@require_safe
def detail(request, group_id):
    me = request.current_user['userid']
    try:
        group = _visible_group(group_id, me)
        is_member = group['my_role'] is not None
        context = {'group': group, 'is_member': is_member, 'is_admin': group['my_role'] == 'admin'}
        if is_member:
            pager = paginate(repository.count_posts(group_id), parse_page(request), POSTS_PER_PAGE)
            posts = repository.list_posts(group_id, pager.per_page, pager.offset)
            by_post = {}
            for comment in repository.list_comments([p['post_id'] for p in posts]):
                by_post.setdefault(comment['post_id'], []).append(comment)
            for post in posts:
                post['comments'] = by_post.get(post['post_id'], [])
            context.update(posts=posts, pager=pager, members=repository.list_members(group_id, GROUP_MEMBERS_SHOWN),
                           events=events_repository.upcoming_for_group(me, local_now(), group_id, GROUP_EVENTS_SHOWN),
                           querystring=querystring_without_page(request), next_url=request.get_full_path())
    except Http404:
        raise
    except Exception:
        logger.exception('Could not load the group')
        messages.error(request, 'Could not load that group. Please try again.')
        return redirect('groups:list')
    return render(request, 'groups/detail.html', context)


def _group_action(request, action, outcomes):
    try:
        outcome = action()
    except Exception:
        logger.exception('Group action failed')
        messages.error(request, GENERIC_ERROR)
        return redirect(safe_next_url(request, 'groups:list'))
    level, text = outcomes[outcome]
    level(request, text)
    return redirect(safe_next_url(request, 'groups:list'))


@login_required_custom
@require_POST
def join(request, group_id):
    me = request.current_user['userid']
    try:
        outcome, new_admin = repository.join_group(me, group_id)
    except Exception:
        logger.exception('Could not join the group')
        messages.error(request, GENERIC_ERROR)
        return redirect('groups:list')
    if outcome == 'missing':
        raise Http404('No such group')
    if new_admin is not None:
        _tell_new_admin(group_id, new_admin)
    if outcome == 'joined':
        messages.success(request, 'You joined the group. It had no admin, so you are its admin now.'
                         if new_admin == me else 'You joined the group.')
    else:
        messages.info(request, 'You are already a member.')
    return redirect(safe_next_url(request, reverse('groups:detail', args=[group_id])))


@login_required_custom
@require_POST
def leave(request, group_id):
    outcomes = {
        'left': (messages.success, 'You left the group.'),
        'not_member': (messages.info, 'You are not a member of that group.'),
        'only_admin': (messages.error, 'You are the only admin. Open Manage members and choose "Hand over and leave", or delete the group.'),
        'only_member': (messages.error, 'You are the only member, so you cannot leave. You can delete the group instead.'),
    }
    return _group_action(request, lambda: repository.leave_group(request.current_user['userid'], group_id), outcomes)


def _tell_new_admin(group_id, user_id):
    """Notify somebody who has just become an admin. A failure here never undoes the change."""
    try:
        group = repository.get_group(group_id, user_id)
    except Exception:
        logger.exception('Could not look up the group for a notification')
        return
    if group is not None:
        notify('group_admin', user_id, group_id=group_id, group_name=group['group_name'])


def _write_allowed(request):
    if hit_fixed_window('group_write', str(request.current_user['userid']),
                        GROUP_WRITE_RATE_MAX, GROUP_WRITE_RATE_WINDOW):
        return True
    messages.error(request, 'You are posting too fast. Please wait a moment.')
    return False


@login_required_custom
@require_POST
def post_create(request, group_id):
    form = PostForm(request.POST)
    if not form.is_valid():
        messages.error(request, form.errors['content'][0])
    elif _write_allowed(request):
        try:
            if repository.create_post(request.current_user['userid'], group_id, form.cleaned_data['content']):
                messages.success(request, 'Posted.')
            else:
                messages.error(request, 'Only members can post in this group.')
        except Exception:
            logger.exception('Could not create the post')
            messages.error(request, GENERIC_ERROR)
    return redirect(safe_next_url(request, 'groups:list'))


@login_required_custom
@require_POST
def comment_create(request, post_id):
    form = CommentForm(request.POST)
    if not form.is_valid():
        messages.error(request, form.errors['content'][0])
    elif _write_allowed(request):
        try:
            if repository.create_comment(request.current_user['userid'], post_id, form.cleaned_data['content']) is None:
                messages.error(request, 'You cannot comment on that post.')
        except Exception:
            logger.exception('Could not create the comment')
            messages.error(request, GENERIC_ERROR)
    return redirect(safe_next_url(request, 'groups:list'))


@login_required_custom
@require_POST
def post_delete(request, post_id):
    try:
        done = repository.delete_post(request.current_user['userid'], post_id)
    except Exception:
        logger.exception('Could not delete the post')
        messages.error(request, GENERIC_ERROR)
    else:
        (messages.success if done else messages.error)(
            request, 'Post deleted.' if done else 'You cannot delete that post.')
    return redirect(safe_next_url(request, 'groups:list'))


@login_required_custom
@require_POST
def comment_delete(request, comment_id):
    try:
        done = repository.delete_comment(request.current_user['userid'], comment_id)
    except Exception:
        logger.exception('Could not delete the comment')
        messages.error(request, GENERIC_ERROR)
    else:
        (messages.success if done else messages.error)(
            request, 'Comment deleted.' if done else 'You cannot delete that comment.')
    return redirect(safe_next_url(request, 'groups:list'))


# --- Admin tools -----------------------------------------------------------------------
def _admin_group(request, group_id):
    """The group, but only for its admins: outsiders of a private group get 404, other users are told no."""
    group = _visible_group(group_id, request.current_user['userid'])
    if group['my_role'] != 'admin':
        messages.error(request, 'Only group admins can do that.')
        return None
    return group


@login_required_custom
@require_http_methods(['GET', 'POST'])
def edit(request, group_id):
    try:
        group = _admin_group(request, group_id)
        if group is None:
            return redirect('groups:detail', group_id=group_id)
        current = repository.get_edit_data(group_id)
        form = GroupForm(request.POST if request.method == 'POST' else None, initial={
            'group_name': current['group_name'], 'description': current['description'],
            'is_private': current['is_private'], 'interests': [str(i) for i in current['interest_ids']]})
        valid = request.method == 'POST' and form.is_valid()
    except Http404:
        raise
    except Exception:
        logger.exception('Could not open the edit-group page')
        messages.error(request, GENERIC_ERROR)
        return redirect('groups:detail', group_id=group_id)
    if valid:
        data = form.cleaned_data
        try:
            repository.update_group(group_id, data['group_name'], data['description'], data['is_private'],
                                    [int(i) for i in data['interests']])
        except Exception:
            logger.exception('Could not update the group')
            form.add_error(None, GENERIC_ERROR)
        else:
            messages.success(request, 'Group updated.')
            return redirect('groups:detail', group_id=group_id)
    return render(request, 'groups/edit.html', {'form': form, 'group': group})


@login_required_custom
@require_safe
def members(request, group_id):
    me = request.current_user['userid']
    try:
        group = _visible_group(group_id, me)
        if group['my_role'] is None:
            messages.info(request, 'Join the group to see its members.')
            return redirect('groups:detail', group_id=group_id)
        pager = paginate(repository.count_members(group_id), parse_page(request), MEMBERS_PER_PAGE)
        rows = repository.list_members_page(group_id, pager.per_page, pager.offset)
        only_admin = group['my_role'] == 'admin' and repository.count_admins(group_id) == 1
        invited = (invitations.for_group(group_id)
                   if group['my_role'] == 'admin' and group['is_private'] else [])
    except Http404:
        raise
    except Exception:
        logger.exception('Could not load members')
        messages.error(request, GENERIC_ERROR)
        return redirect('groups:detail', group_id=group_id)
    return render(request, 'groups/members.html', {
        'group': group, 'rows': rows, 'pager': pager, 'is_admin': group['my_role'] == 'admin',
        'next_url': request.get_full_path(), 'add_form': MemberAddForm(), 'only_admin': only_admin, 'invited': invited,
    })


def _member_action(request, group_id, run, outcomes):
    me = request.current_user['userid']
    _visible_group(group_id, me)  # 404 for outsiders of a private group
    try:
        outcome = run(me)
    except Exception:
        logger.exception('Member action failed')
        messages.error(request, GENERIC_ERROR)
    else:
        level, text = outcomes[outcome]
        level(request, text)
        return outcome
    return None


def _back_to_members(request, group_id):
    return redirect(safe_next_url(request, reverse('groups:members', args=[group_id])))


@login_required_custom
@require_POST
def member_remove(request, group_id, user_id):
    outcomes = {
        'removed': (messages.success, 'Member removed.'),
        'forbidden': (messages.error, 'Only group admins can do that.'),
        'self': (messages.error, 'Use "Leave group" to remove yourself.'),
        'missing': (messages.info, 'That person is not a member.'),
    }
    _member_action(request, group_id, lambda me: repository.remove_member(me, group_id, user_id), outcomes)
    return _back_to_members(request, group_id)


@login_required_custom
@require_POST
def member_role(request, group_id, user_id):
    role = 'admin' if request.POST.get('role') == 'admin' else 'member'
    outcomes = {
        'changed': (messages.success, 'Now an admin.' if role == 'admin' else 'No longer an admin.'),
        'same': (messages.info, 'Nothing changed.'),
        'forbidden': (messages.error, 'Only group admins can do that.'),
        'self': (messages.error, 'You cannot change your own role. Ask another admin.'),
        'missing': (messages.info, 'That person is not a member.'),
    }
    outcome = _member_action(request, group_id, lambda me: repository.set_role(me, group_id, user_id, role), outcomes)
    if outcome == 'changed' and role == 'admin':
        _tell_new_admin(group_id, user_id)
    return _back_to_members(request, group_id)


@login_required_custom
@require_POST
def hand_over(request, group_id, user_id):
    outcomes = {
        'handed': (messages.success, 'You handed the group over and left it.'),
        'forbidden': (messages.error, 'Only group admins can do that.'),
        'self': (messages.error, 'Choose somebody else to take over.'),
        'missing': (messages.info, 'That person is not a member.'),
        'restricted': (messages.error, 'That account is suspended, so it cannot take over a group.'),
    }
    outcome = _member_action(request, group_id, lambda me: repository.hand_over(me, group_id, user_id), outcomes)
    if outcome == 'handed':
        _tell_new_admin(group_id, user_id)
        return redirect('groups:list')   # a private group is no longer visible to the person who left
    return _back_to_members(request, group_id)


@login_required_custom
@require_POST
def step_down(request, group_id):
    outcomes = {
        'done': (messages.success, 'You are now a regular member.'),
        'not_admin': (messages.info, 'You are not an admin of this group.'),
        'only_admin': (messages.error, 'You are the only admin, so you cannot step down yet.'),
    }
    _member_action(request, group_id, lambda me: repository.step_down(me, group_id), outcomes)
    return _back_to_members(request, group_id)


@login_required_custom
@require_POST
def member_invite(request, group_id):
    form = MemberAddForm(request.POST)
    me = request.current_user['userid']
    group = _visible_group(group_id, me)
    if not form.is_valid():
        messages.error(request, 'Please type a username.')
        return _back_to_members(request, group_id)
    try:
        if not hit_fixed_window('group_invite', str(me), GROUP_INVITE_RATE_MAX, GROUP_INVITE_RATE_WINDOW):
            messages.error(request, 'You are inviting people too fast. Please try again later.')
            return _back_to_members(request, group_id)
        outcome, user = invitations.invite(me, group_id, form.cleaned_data['username'])
    except Exception:
        logger.exception('Could not send the invitation')
        messages.error(request, GENERIC_ERROR)
        return _back_to_members(request, group_id)
    name = user['username'] if user else ''
    level, text = {
        'invited': (messages.success, f'Invitation sent to {name}.'),
        'forbidden': (messages.error, 'Only group admins can do that.'),
        'public': (messages.info, 'People join public groups themselves.'),
        'not_found': (messages.error, 'No one has that username.'),
        'restricted': (messages.error, 'That account cannot be invited.'),
        'not_friend': (messages.error, 'You can only invite your friends. Send them a friend request first.'),
        'member': (messages.info, f'{name} is already a member.'),
        'pending': (messages.info, f'{name} already has an invitation waiting.'),
    }[outcome]
    level(request, text)
    if outcome == 'invited':
        notify('group_invite', user['userid'], inviter_name=request.current_user['username'],
               group_name=group['group_name'])
    return _back_to_members(request, group_id)


@login_required_custom
@require_POST
def invite_cancel(request, group_id, user_id):
    outcomes = {
        'cancelled': (messages.success, 'Invitation cancelled.'),
        'forbidden': (messages.error, 'Only group admins can do that.'),
        'missing': (messages.info, 'That invitation is no longer waiting.'),
    }
    _member_action(request, group_id, lambda me: invitations.cancel(me, group_id, user_id), outcomes)
    return _back_to_members(request, group_id)


# No _visible_group here: the person answering is not a member, so the private group is hidden from them.
# The invitation itself is the permission, and without a live one nothing happens.
@login_required_custom
@require_POST
def invite_accept(request, group_id):
    try:
        outcome = invitations.accept(request.current_user['userid'], group_id)
    except Exception:
        logger.exception('Could not accept the invitation')
        messages.error(request, GENERIC_ERROR)
        return redirect('groups:list')
    if outcome == 'accepted':
        messages.success(request, 'You joined the group.')
        return redirect('groups:detail', group_id=group_id)
    messages.info(request, 'That invitation is no longer available.')
    return redirect('groups:list')


@login_required_custom
@require_POST
def invite_decline(request, group_id):
    try:
        outcome = invitations.decline(request.current_user['userid'], group_id)
    except Exception:
        logger.exception('Could not decline the invitation')
        messages.error(request, GENERIC_ERROR)
    else:
        if outcome == 'declined':
            messages.success(request, 'Invitation declined.')
        else:
            messages.info(request, 'That invitation is no longer available.')
    return redirect('groups:list')


@login_required_custom
@require_http_methods(['GET', 'POST'])
def delete(request, group_id):
    me = request.current_user['userid']
    try:
        group = _admin_group(request, group_id)
        if group is None:
            return redirect('groups:detail', group_id=group_id)
        if request.method == 'POST':
            outcome = repository.delete_group(me, group_id, request.POST.get('confirm_name', '').strip())
            if outcome == 'deleted':
                messages.success(request, f'The group "{group["group_name"]}" was deleted.')
                return redirect('groups:list')
            messages.error(request, 'The name did not match, so nothing was deleted.'
                           if outcome == 'name_mismatch' else 'Only group admins can do that.')
    except Http404:
        raise
    except Exception:
        logger.exception('Could not delete the group')
        messages.error(request, GENERIC_ERROR)
        return redirect('groups:detail', group_id=group_id)
    return render(request, 'groups/delete.html', {'group': group})