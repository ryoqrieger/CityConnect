import logging

from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts import auth, repository
from apps.accounts.forms import LoginForm
from apps.core.decorators import login_required_custom, rate_limited

logger = logging.getLogger(__name__)

GENERIC_LOGIN_ERROR = 'Invalid username or password.'


@rate_limited()
@require_http_methods(['GET', 'POST'])
def login_view(request):
    if request.current_user:
        return redirect('accounts:dashboard')

    form = LoginForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST':
        limiter = request.rate_limiter
        if limiter.is_locked():
            form.add_error(None, limiter.lock_message())  # blocked tries are not counted
        elif form.is_valid():
            try:
                user = auth.check_credentials(form.cleaned_data['username'], form.cleaned_data['password'])
            except Exception:
                logger.exception('Login failed because of a database problem')
                form.add_error(None, 'Something went wrong. Please try again in a moment.')
            else:
                if user is None:
                    limiter.register_failure()
                    form.add_error(None, limiter.lock_message() if limiter.is_locked() else GENERIC_LOGIN_ERROR)
                elif user['is_restricted']:
                    # shown only after the right password, so it does not reveal accounts
                    form.add_error(None, 'Your account has been restricted. Please contact an administrator.')
                else:
                    limiter.reset()
                    auth.log_in(request, user)
                    messages.success(request, f'Welcome back, {user["username"]}!')
                    return redirect(auth.safe_next_url(request, 'accounts:dashboard'))

    return render(request, 'accounts/login.html', {
        'form': form,
        'next': request.POST.get('next') or request.GET.get('next') or '',
    })


@require_POST
def logout_view(request):
    auth.log_out(request)
    messages.success(request, 'You have been signed out.')
    return redirect('core:home')


@login_required_custom
def dashboard(request):
    try:
        data = repository.get_dashboard_data(request.current_user['userid'])
    except Exception:
        logger.exception('Could not load the dashboard')
        messages.error(request, 'Could not load your dashboard. Please try again.')
        data = None
    return render(request, 'accounts/dashboard.html', {'data': data})