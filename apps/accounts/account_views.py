"""Account settings: hub, change email, sign out everywhere, download my data, delete my account."""
import json
import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.hashers import check_password
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts import account_repository, auth, email_change, repository
from apps.accounts.forms import ChangeEmailForm, DeleteAccountForm, OtpForm
from apps.core.components import DATA_EXPORT_RATE_MAX, DATA_EXPORT_RATE_WINDOW
from apps.core.decorators import login_required_custom
from apps.core.ratelimit import RateLimiter, get_client_ip, hit_fixed_window
from apps.core.services import services
from apps.core.utils import local_now
from apps.notifications.services import notify_many

logger = logging.getLogger(__name__)

SEND_FAILED = 'We could not send the email. Please try again in a moment.'
PASSWORD_WRONG = 'That password is not correct.'


def _limiter(scope, user, request):
    """Wrong passwords (and, for email, emails sent) are counted per person and address, like the login."""
    return RateLimiter(scope, user['username'], get_client_ip(request),
                       settings.LOGIN_MAX_ATTEMPTS, settings.LOGIN_WINDOW_SECONDS)


def _best_effort(send, *args):
    """Notices and confirmations must never break the thing they report on."""
    try:
        send(*args)
    except Exception:
        logger.exception('Could not send a notice email')


# --- The hub -------------------------------------------------------------------
@login_required_custom
@require_http_methods(['GET'])
def settings_hub(request):
    """Read-only (the sidebar prefetches it): shows the account and links to each setting."""
    me = request.current_user['userid']
    try:
        account = account_repository.get_account(me)
        pending = email_change.get_pending(me)
    except Exception:
        logger.exception('Could not load the settings page')
        messages.error(request, 'Something went wrong. Please try again.')
        return redirect('accounts:dashboard')
    return render(request, 'accounts/settings.html', {
        'account': account, 'pending_email': email_change.mask_email(pending['new_email']) if pending else None})


# --- Change email ----------------------------------------------------------------
@login_required_custom
@require_http_methods(['GET', 'POST'])
def change_email(request):
    user = request.current_user
    try:
        account = account_repository.get_account(user['userid'])
    except Exception:
        logger.exception('Could not load the account')
        messages.error(request, 'Something went wrong. Please try again.')
        return redirect('accounts:settings')
    form = ChangeEmailForm(request.POST if request.method == 'POST' else None, current_email=account['email'])
    if request.method == 'POST':
        limiter = _limiter('email_change', user, request)
        if limiter.is_locked():
            form.add_error(None, limiter.lock_message())
        elif form.is_valid():
            try:
                if not check_password(form.cleaned_data['password'], repository.get_password_hash(user['userid'])):
                    limiter.register_failure()
                    form.add_error('password', limiter.lock_message() if limiter.is_locked() else PASSWORD_WRONG)
                else:
                    new_email = form.cleaned_data['new_email']
                    code = email_change.generate_code()
                    services.email.send_email_change_code(new_email, user['username'], code, settings.OTP_EXPIRY_MINUTES)
                    limiter.register_failure()          # counts emails sent, so nobody can use us to flood an inbox
                    email_change.start(user['userid'], new_email, code)
                    _best_effort(services.email.send_email_change_requested, account['email'], user['username'],
                                 email_change.mask_email(new_email))
                    messages.success(request, f'We sent a 6-digit code to {new_email}.')
                    return redirect('accounts:verify_email_change')
            except Exception:
                logger.exception('Could not start the email change')
                form.add_error(None, SEND_FAILED)
    return render(request, 'accounts/change_email.html', {'form': form, 'current_email': account['email']})


@login_required_custom
@require_http_methods(['GET', 'POST'])
def verify_email_change(request):
    user = request.current_user
    try:
        pending = email_change.get_pending(user['userid'])
    except Exception:
        logger.exception('Could not load the waiting email change')
        messages.error(request, 'Something went wrong. Please try again.')
        return redirect('accounts:settings')
    if pending is None:
        messages.info(request, 'There is no email change waiting. Start one here.')
        return redirect('accounts:change_email')

    form = OtpForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        try:
            status = email_change.check(user['userid'], pending, form.cleaned_data['code'])
            if status == 'ok':
                old_email = email_change.apply(user['userid'], pending['new_email'])
                if old_email is None:
                    messages.error(request, 'That email address was just taken by someone else. Please try another.')
                    return redirect('accounts:change_email')
                masked = email_change.mask_email(pending['new_email'])
                _best_effort(services.email.send_email_changed, old_email, user['username'], masked)
                messages.success(request, f'Your email is now {pending["new_email"]}.')
                return redirect('accounts:settings')
            if status == 'locked':
                email_change.clear(user['userid'])
                messages.error(request, 'Too many wrong codes. Please start the change again.')
                return redirect('accounts:change_email')
            form.add_error('code', 'This code has expired. Please ask for a new one.' if status == 'expired'
                           else 'That code is not correct.')
        except Exception:
            logger.exception('Could not finish the email change')
            form.add_error(None, 'Something went wrong. Please try again in a moment.')
    return render(request, 'accounts/verify_email.html', {
        'form': form, 'new_email': pending['new_email'], 'resend_wait': pending['wait_seconds'],
        'expiry_minutes': settings.OTP_EXPIRY_MINUTES})


@login_required_custom
@require_POST
def resend_email_code(request):
    user = request.current_user
    try:
        pending = email_change.get_pending(user['userid'])
        if pending is None:
            return redirect('accounts:change_email')
        limiter = _limiter('email_change', user, request)
        if pending['wait_seconds']:
            minutes = max(1, -(-pending['wait_seconds'] // 60))
            messages.warning(request, f'Please wait {minutes} more minute(s) before asking for a new code.')
        elif limiter.is_locked():
            messages.error(request, limiter.lock_message())
        else:
            code = email_change.generate_code()
            try:
                services.email.send_email_change_code(pending['new_email'], user['username'], code,
                                                      settings.OTP_EXPIRY_MINUTES)
            except Exception:
                logger.exception('Could not send the email-change code')
                messages.error(request, SEND_FAILED)
            else:
                limiter.register_failure()
                email_change.renew(user['userid'], code)
                messages.success(request, f'We sent a new code to {pending["new_email"]}.')
    except Exception:
        logger.exception('Could not resend the email-change code')
        messages.error(request, 'Something went wrong. Please try again.')
    return redirect('accounts:verify_email_change')


@login_required_custom
@require_POST
def cancel_email_change(request):
    try:
        email_change.clear(request.current_user['userid'])
        messages.info(request, 'The email change was cancelled. Your email stays the same.')
    except Exception:
        logger.exception('Could not cancel the email change')
        messages.error(request, 'Something went wrong. Please try again.')
    return redirect('accounts:settings')


# --- Sign out everywhere -----------------------------------------------------------
@login_required_custom
@require_POST
def sign_out_everywhere(request):
    try:
        account_repository.sign_out_everywhere(request.current_user['userid'])
    except Exception:
        logger.exception('Could not sign out everywhere')
        messages.error(request, 'Something went wrong. Please try again.')
        return redirect('accounts:settings')
    auth.log_out(request)       # this device too: every session, including this one, ends
    messages.success(request, 'You were signed out of every device. Please sign in again.')
    return redirect('accounts:login')


# --- Download my data -----------------------------------------------------------------
@login_required_custom
@require_POST
def download_data(request):
    user = request.current_user
    try:
        if not hit_fixed_window('data_export', str(user['userid']), DATA_EXPORT_RATE_MAX, DATA_EXPORT_RATE_WINDOW):
            messages.error(request, 'You have downloaded your data a few times already. Please try again later.')
            return redirect('accounts:settings')
        data = account_repository.export_data(user['userid'])
    except Exception:
        logger.exception('Could not build the data download')
        messages.error(request, 'Something went wrong. Please try again.')
        return redirect('accounts:settings')
    data['exported_at'] = timezone.now()
    body = json.dumps(data, indent=2, ensure_ascii=False, default=str)
    response = HttpResponse(body, content_type='application/json; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="cityconnect-data-{user["username"]}.json"'
    response['Cache-Control'] = 'no-store'
    return response


# --- Delete my account -------------------------------------------------------------------
@login_required_custom
@require_http_methods(['GET', 'POST'])
def delete_account(request):
    user = request.current_user
    form = DeleteAccountForm(request.POST if request.method == 'POST' else None, expected_username=user['username'])
    try:
        summary = account_repository.delete_summary(user['userid'], local_now())
    except Exception:
        logger.exception('Could not load the delete page')
        messages.error(request, 'Something went wrong. Please try again.')
        return redirect('accounts:settings')

    if request.method == 'POST':
        limiter = _limiter('account_delete', user, request)
        if limiter.is_locked():
            form.add_error(None, limiter.lock_message())
        elif form.is_valid():
            try:
                if not check_password(form.cleaned_data['password'], repository.get_password_hash(user['userid'])):
                    limiter.register_failure()
                    form.add_error('password', limiter.lock_message() if limiter.is_locked() else PASSWORD_WRONG)
                else:
                    result = account_repository.delete_account(user['userid'], local_now())
                    if result['status'] == 'last_admin':
                        form.add_error(None, 'You are the only administrator. Make someone else an administrator '
                                             'first, then delete your account.')
                    elif result['status'] == 'deleted':
                        limiter.reset()
                        for moved in result['promoted']:
                            notify_many('waitlist_promoted', moved['user_ids'], event_id=moved['event_id'],
                                        event_name=moved['event_name'])
                        for group in result['new_admins']:
                            notify_many('group_admin', [group['user_id']], group_id=group['group_id'],
                                        group_name=group['group_name'])
                        for event in result['cancelled']:
                            notify_many('event_cancelled', event['attendee_ids'], event_name=event['event_name'])
                        _best_effort(services.email.send_account_deleted, result['email'], result['username'])
                        auth.log_out(request)
                        messages.success(request, 'Your account was deleted.')
                        return redirect('core:home')
                    else:
                        return redirect('accounts:login')
            except Exception:
                logger.exception('Could not delete the account')
                form.add_error(None, 'Something went wrong and nothing was deleted. Please try again.')
    return render(request, 'accounts/delete_account.html', {'form': form, 'summary': summary})