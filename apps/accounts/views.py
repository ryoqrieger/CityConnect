import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.hashers import make_password
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_POST, require_safe
from psycopg2 import errors as pg_errors

from apps.accounts import auth, otp, repository
from apps.accounts.forms import LoginForm, OtpForm, SignupForm
from apps.core.decorators import login_required_custom, rate_limited
from apps.core.ratelimit import RateLimiter, get_client_ip
from apps.core.services import services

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


# --- Signup with email verification ------------------------------------------
SEND_FAILED = 'We could not send the verification email. Please try again in a moment.'


@rate_limited(scope='signup_otp', field='email')
@require_http_methods(['GET', 'POST'])
def signup(request):
    if request.current_user:
        return redirect('accounts:dashboard')
    try:
        form = SignupForm(request.POST if request.method == 'POST' else None)
        valid = request.method == 'POST' and form.is_valid()
    except Exception:
        logger.exception('Signup page could not reach the database')
        messages.error(request, 'Something went wrong. Please try again in a moment.')
        return redirect('core:home')

    if valid:
        limiter = request.rate_limiter  # counts verification emails sent to this address
        if limiter.is_locked():
            form.add_error(None, limiter.lock_message())
        else:
            data = form.cleaned_data
            code = otp.generate_code()
            try:
                services.email.send_otp(data['email'], data['username'], code, settings.OTP_EXPIRY_MINUTES)
            except Exception:
                logger.exception('Could not send the verification email')
                form.add_error(None, SEND_FAILED)
            else:
                limiter.register_failure()
                otp.start(request, {
                    'username': data['username'], 'email': data['email'], 'gender': data['gender'],
                    'password_hash': make_password(data['password']),
                    'city_code': int(data['city']), 'postal_code': int(data['neighborhood']),
                    'interests': [int(i) for i in data['interests']],
                }, code)
                messages.success(request, f'We sent a 6-digit code to {data["email"]}.')
                return redirect('accounts:verify_signup')

    return render(request, 'accounts/signup.html', {'form': form})


@require_http_methods(['GET', 'POST'])
def verify_signup(request):
    if request.current_user:
        return redirect('accounts:dashboard')
    pending = otp.get_pending(request)
    if pending is None:
        messages.info(request, 'Please fill in the signup form first.')
        return redirect('accounts:signup')

    form = OtpForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        status = otp.check(request, form.cleaned_data['code'])
        if status == 'ok':
            return _finish_signup(request, pending)
        if status == 'locked':
            otp.clear(request)
            messages.error(request, 'Too many wrong codes. Please start your signup again.')
            return redirect('accounts:signup')
        if status == 'expired':
            form.add_error('code', 'This code has expired. Please request a new one.')
        else:
            form.add_error('code', 'That code is not correct.')
        pending = otp.get_pending(request)

    return render(request, 'accounts/verify_signup.html', {
        'form': form, 'email': pending['email'],
        'resend_wait': otp.resend_wait_seconds(pending),
        'expiry_minutes': settings.OTP_EXPIRY_MINUTES,
    })


def _finish_signup(request, pending):
    """The code was right: create the account, sign the person in."""
    try:
        user = repository.create_user(
            pending['username'], pending['email'], pending['gender'], pending['password_hash'],
            pending['city_code'], pending['postal_code'], pending['interests'])
    except pg_errors.UniqueViolation:
        otp.clear(request)
        messages.error(request, 'That username or email was just taken. Please sign up again.')
        return redirect('accounts:signup')
    except Exception:
        logger.exception('Could not create the account')
        messages.error(request, 'Something went wrong creating your account. Please try again.')
        return redirect('accounts:verify_signup')

    try:  # the welcome email is a nicety: never fail signup because of it
        services.email.send_welcome(pending['email'], pending['username'])
    except Exception:
        logger.exception('Could not send the welcome email')
    auth.log_in(request, user)  # flushes the session, which also removes the pending signup
    messages.success(request, f'Welcome to CityConnect, {user["username"]}!')
    return redirect('accounts:dashboard')


@require_POST
def resend_signup_code(request):
    pending = otp.get_pending(request)
    if pending is None:
        return redirect('accounts:signup')
    # same limiter (and counter) the signup form uses for this email address
    limiter = RateLimiter('signup_otp', pending['email'], get_client_ip(request),
                          settings.LOGIN_MAX_ATTEMPTS, settings.LOGIN_WINDOW_SECONDS)
    wait = otp.resend_wait_seconds(pending)
    if wait:
        minutes = max(1, -(-wait // 60))
        messages.warning(request, f'Please wait {minutes} more minute(s) before asking for a new code.')
    elif limiter.is_locked():
        messages.error(request, limiter.lock_message())
    else:
        code = otp.generate_code()
        try:
            services.email.send_otp(pending['email'], pending['username'], code, settings.OTP_EXPIRY_MINUTES)
        except Exception:
            logger.exception('Could not resend the verification email')
            messages.error(request, SEND_FAILED)
        else:
            limiter.register_failure()
            otp.renew(request, code)
            messages.success(request, f'A new code was sent to {pending["email"]}.')
    return redirect('accounts:verify_signup')


@require_safe
def neighborhoods_json(request):
    """Neighborhoods of one city, for the signup form's city -> neighborhood menu."""
    city = request.GET.get('city', '')
    if not city.isdigit():
        return JsonResponse({'neighborhoods': []}, status=400)
    try:
        rows = repository.get_neighborhoods(int(city))
    except Exception:
        logger.exception('Could not load neighborhoods')
        return JsonResponse({'neighborhoods': []}, status=500)
    return JsonResponse({'neighborhoods': [
        {'postal_code': r['postal_code'], 'area_name': r['area_name']} for r in rows]})