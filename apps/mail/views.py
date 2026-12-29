import logging

from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from apps.accounts.auth import safe_next_url
from apps.core.components import MAIL_BULK_MAX, MAIL_FRIEND_CHOICES, MAIL_PER_PAGE, MAIL_SEARCH_MAX
from apps.core.decorators import login_required_custom
from apps.core.utils import paginate, parse_page, querystring_without_page
from apps.mail import repository, services
from apps.mail.forms import ComposeForm
from apps.mail.services import MailError

logger = logging.getLogger(__name__)

GENERIC_ERROR = 'Something went wrong. Please try again in a moment.'

# Bulk actions: which each folder offers, and how to say what happened
_BULK = {
    'inbox': {'read': 'marked as read', 'unread': 'marked as unread', 'delete': 'moved to the Bin'},
    'sent': {'delete': 'moved to the Bin'},
    'bin': {'restore': 'restored', 'purge': 'deleted forever'},
}


@login_required_custom
@require_safe
def index(request):
    return redirect('mail:inbox')


def _folder(request, folder):
    me = request.current_user['userid']
    # PostgreSQL text cannot hold a NUL character, so it is dropped from the search
    query = request.GET.get('q', '').replace('\x00', '').strip()[:MAIL_SEARCH_MAX]
    try:
        pager = paginate(repository.count_folder(me, folder, query), parse_page(request), MAIL_PER_PAGE)
        rows = repository.list_folder(me, folder, pager.per_page, pager.offset, query)
    except Exception:
        logger.exception('Could not load the %s folder', folder)
        messages.error(request, 'Could not load your mail. Please try again.')
        return redirect('accounts:dashboard')
    return render(request, 'mail/folder.html', {
        'folder': folder, 'rows': rows, 'pager': pager, 'next_url': request.get_full_path(),
        'query': query, 'querystring': querystring_without_page(request), 'search_max': MAIL_SEARCH_MAX})


@login_required_custom
@require_safe
def inbox(request):
    return _folder(request, 'inbox')


@login_required_custom
@require_safe
def sent(request):
    return _folder(request, 'sent')


def _compose_page(request, form):
    try:
        friends = repository.friend_usernames(request.current_user['userid'], MAIL_FRIEND_CHOICES)
    except Exception:
        logger.exception('Could not load friend suggestions')
        friends = []
    return render(request, 'mail/compose.html', {'form': form, 'friends': friends})


def _reply_initial(request, reply_id):
    """Prefill for a reply: only to a mail I received, and not deleted forever."""
    mail = repository.get_mail(request.current_user['userid'], reply_id)
    if mail is None or mail['is_sender']:
        raise Http404('Mail not found.')
    return {'to': mail['sender_name'], 'subject': services.reply_subject(mail['subject'])}


@login_required_custom
@require_safe
def bin_folder(request):
    return _folder(request, 'bin')


@login_required_custom
@require_http_methods(['GET', 'POST'])
def compose(request):
    me = request.current_user['userid']
    if request.method == 'POST':
        form = ComposeForm(request.POST)
        if form.is_valid():
            try:
                data = form.cleaned_data
                _, to_name = services.send(me, request.current_user['username'], data['to'],
                                           data['subject'], data['body'])
            except MailError as error:
                form.add_error(error.field, str(error))
            except Exception:
                logger.exception('Could not send the mail')
                form.add_error(None, GENERIC_ERROR)
            else:
                messages.success(request, f'Your mail was sent to {to_name}.')
                return redirect('mail:sent')
        return _compose_page(request, form)

    initial = {}
    reply_id = request.GET.get('reply', '')
    if reply_id.isdigit():
        try:
            initial = _reply_initial(request, int(reply_id))
        except Http404:
            raise
        except Exception:
            logger.exception('Could not prepare the reply')
            messages.error(request, GENERIC_ERROR)
            return redirect('mail:inbox')
    elif request.GET.get('to'):
        initial = {'to': request.GET['to'][:30]}
    return _compose_page(request, ComposeForm(initial=initial))


@login_required_custom
@require_safe
def read(request, mail_id):
    me = request.current_user['userid']
    try:
        mail = repository.get_mail(me, mail_id)
        if mail is None:
            raise Http404('Mail not found.')
        if not mail['is_sender'] and not mail['is_read']:
            if repository.mark_read(me, mail_id) and not mail['is_binned']:
                request.current_user['unread_mail'] = max(0, request.current_user['unread_mail'] - 1)
            mail['is_read'] = True
    except Http404:
        raise
    except Exception:
        logger.exception('Could not open the mail')
        messages.error(request, 'Could not open that mail. Please try again.')
        return redirect('mail:inbox')
    return render(request, 'mail/read.html', {'mail': mail})


def _bin_action(request, mail_id, action, success, fail, default):
    try:
        done = action(request.current_user['userid'], mail_id)
    except Exception:
        logger.exception('Mail action failed')
        messages.error(request, GENERIC_ERROR)
        return redirect(safe_next_url(request, default))
    if done:
        messages.success(request, success)
    else:
        messages.error(request, fail)
    return redirect(safe_next_url(request, default))


@login_required_custom
@require_POST
def delete(request, mail_id):
    """Move a mail to my Bin."""
    return _bin_action(request, mail_id, repository.move_to_bin, 'Mail moved to the Bin.',
                       'That mail could not be found.', 'mail:inbox')


@login_required_custom
@require_POST
def restore(request, mail_id):
    return _bin_action(request, mail_id, repository.restore, 'Mail restored.',
                       'That mail is not in your Bin.', 'mail:bin')


@login_required_custom
@require_POST
def purge(request, mail_id):
    """Delete a mail from my Bin forever."""
    return _bin_action(request, mail_id, repository.purge, 'Mail deleted forever.',
                       'That mail is not in your Bin.', 'mail:bin')


@login_required_custom
@require_POST
def empty_bin(request):
    try:
        count = repository.empty_bin(request.current_user['userid'])
    except Exception:
        logger.exception('Could not empty the Bin')
        messages.error(request, GENERIC_ERROR)
        return redirect('mail:bin')
    if count:
        messages.success(request, f'Bin emptied: {count} mail{"s" if count != 1 else ""} deleted forever.')
    else:
        messages.info(request, 'Your Bin is already empty.')
    return redirect('mail:bin')


def _run_bulk(me, action, mail_ids):
    """How many mails changed."""
    if action in ('read', 'unread'):
        return repository.set_read(me, mail_ids, action == 'read')
    run = {'delete': repository.move_many_to_bin, 'restore': repository.restore_many,
           'purge': repository.purge_many}[action]
    return run(me, mail_ids)


@login_required_custom
@require_POST
def bulk(request, folder):
    """One action on every ticked mail of a folder."""
    if folder not in _BULK:
        raise Http404('No such folder.')
    default = f'mail:{folder}'
    action = request.POST.get('action', '')
    mail_ids = [int(i) for i in request.POST.getlist('ids')[:MAIL_BULK_MAX]
                if i.isascii() and i.isdigit() and len(i) < 10]
    if action not in _BULK[folder]:
        messages.error(request, 'Choose one of the buttons above the list.')
    elif not mail_ids:
        messages.info(request, 'Tick at least one mail first.')
    else:
        try:
            count = _run_bulk(request.current_user['userid'], action, mail_ids)
        except Exception:
            logger.exception('Bulk mail action failed')
            messages.error(request, GENERIC_ERROR)
        else:
            if count:
                messages.success(request, f'{count} mail{"s" if count != 1 else ""} {_BULK[folder][action]}.')
            else:
                messages.info(request, 'Nothing needed changing.')
    return redirect(safe_next_url(request, default))


@login_required_custom
@require_POST
def mark_unread(request, mail_id):
    """From an open mail. Always goes back to the Inbox, because reopening the mail would mark it read."""
    return _bin_action(request, mail_id, lambda me, mail: repository.set_read(me, [mail], False) == 1,
                       'Marked as unread.', 'That mail could not be marked as unread.', 'mail:inbox')