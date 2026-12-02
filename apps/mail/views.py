import logging

from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_safe

from apps.core.components import MAIL_FRIEND_CHOICES, MAIL_PER_PAGE
from apps.core.decorators import login_required_custom
from apps.core.utils import paginate, parse_page
from apps.mail import repository, services
from apps.mail.forms import ComposeForm
from apps.mail.services import MailError

logger = logging.getLogger(__name__)

GENERIC_ERROR = 'Something went wrong. Please try again in a moment.'


@login_required_custom
@require_safe
def index(request):
    return redirect('mail:inbox')


def _folder(request, folder):
    me = request.current_user['userid']
    try:
        pager = paginate(repository.count_folder(me, folder), parse_page(request), MAIL_PER_PAGE)
        rows = repository.list_folder(me, folder, pager.per_page, pager.offset)
    except Exception:
        logger.exception('Could not load the %s folder', folder)
        messages.error(request, 'Could not load your mail. Please try again.')
        return redirect('accounts:dashboard')
    return render(request, 'mail/folder.html', {'folder': folder, 'rows': rows, 'pager': pager})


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
@require_http_methods(['GET', 'POST'])
def compose(request):
    me = request.current_user['userid']
    if request.method == 'POST':
        form = ComposeForm(request.POST)
        if form.is_valid():
            try:
                _, to_name = services.send(me, form.cleaned_data['to'], form.cleaned_data['subject'],
                                           form.cleaned_data['body'])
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