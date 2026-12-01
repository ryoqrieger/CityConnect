import logging

from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from apps.accounts import repository as accounts_repository
from apps.accounts.auth import safe_next_url
from apps.core.components import (GROUP_MEMBERS_SHOWN, GROUP_WRITE_RATE_MAX, GROUP_WRITE_RATE_WINDOW,
                                  GROUPS_PER_PAGE, POSTS_PER_PAGE)
from apps.core.decorators import login_required_custom
from apps.core.ratelimit import hit_fixed_window
from apps.core.utils import paginate, parse_page, querystring_without_page
from apps.groups import repository
from apps.groups.forms import CommentForm, GroupForm, PostForm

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
        interests = accounts_repository.get_interests()
    except Exception:
        logger.exception('Could not load groups')
        messages.error(request, 'Could not load groups. Please try again.')
        return redirect('accounts:dashboard')
    return render(request, 'groups/list.html', {
        'rows': rows, 'pager': pager, 'tab': tab, 'interest_id': interest_id, 'interests': interests,
        'querystring': querystring_without_page(request),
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
        outcome = repository.join_group(me, group_id)
    except Exception:
        logger.exception('Could not join the group')
        messages.error(request, GENERIC_ERROR)
        return redirect('groups:list')
    if outcome == 'missing':
        raise Http404('No such group')
    if outcome == 'joined':
        messages.success(request, 'You joined the group.')
    else:
        messages.info(request, 'You are already a member.')
    return redirect(safe_next_url(request, reverse('groups:detail', args=[group_id])))


@login_required_custom
@require_POST
def leave(request, group_id):
    outcomes = {
        'left': (messages.success, 'You left the group.'),
        'not_member': (messages.info, 'You are not a member of that group.'),
        'only_admin': (messages.error, 'You are the only admin. Make another member an admin before you leave.'),
        'only_member': (messages.error, 'You are the only member, so you cannot leave. An admin can delete the group.'),
    }
    return _group_action(request, lambda: repository.leave_group(request.current_user['userid'], group_id), outcomes)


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
            request, 'Post deleted.' if done else 'You can only delete your own posts.')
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
            request, 'Comment deleted.' if done else 'You can only delete your own comments.')
    return redirect(safe_next_url(request, 'groups:list'))