import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.hashers import check_password, make_password
from django.http import Http404, HttpResponse, HttpResponseNotModified, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST, require_safe
from psycopg2 import errors as pg_errors

from apps.accounts import auth, matching, otp, repository, tokens
from apps.accounts.forms import (ChangePasswordForm, EditProfileForm, ForgotPasswordForm,
                                 LoginForm, NewPasswordForm, OtpForm, PrivacyForm, SignupForm)
from apps.accounts.privacy import profile_access
from apps.ratings import repository as ratings_repository
from apps.social import repository as social_repository
from apps.core.decorators import login_required_custom, rate_limited
from apps.core.blocking import is_blocked_between
from apps.core.components import BLOCKS_PER_PAGE, REVIEWS_PER_PAGE, SESSION_FINGERPRINT_KEY, PEOPLE_SUGGESTIONS_SHOWN
from apps.core.utils import local_now, paginate, parse_page, querystring_without_page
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
    try:
        suggestions = matching.people_you_may_know(request.current_user['userid'], PEOPLE_SUGGESTIONS_SHOWN)
    except Exception:
        logger.exception('Could not load people you may know')
        suggestions = []
    return render(request, 'accounts/dashboard.html', {
        'data': data, 'suggestions': suggestions, 'next_url': request.get_full_path()})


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


# --- Forgotten password -------------------------------------------------------
RESET_SENT = 'If that email is registered, we have sent a link to reset the password.'


@rate_limited(scope='password_reset', field='email')
@require_http_methods(['GET', 'POST'])
def forgot_password(request):
    if request.current_user:
        return redirect('accounts:change_password')
    form = ForgotPasswordForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        limiter = request.rate_limiter
        if limiter.is_locked():
            form.add_error(None, limiter.lock_message())
        else:
            limiter.register_failure()  # every request counts, whether or not the email exists
            try:
                user = repository.get_user_by_email(form.cleaned_data['email'])
                if user:
                    link = request.build_absolute_uri(
                        reverse('accounts:reset_password', args=[tokens.make_token(user)]))
                    services.email.send_password_reset(
                        form.cleaned_data['email'], user['username'], link,
                        settings.PASSWORD_RESET_TIMEOUT // 60)
            except Exception:
                logger.exception('Password reset email failed')
            # the same answer for every address, so nobody can discover who is registered
            messages.success(request, RESET_SENT)
            return redirect('accounts:login')
    return render(request, 'accounts/forgot_password.html', {'form': form})


@require_http_methods(['GET', 'POST'])
def reset_password(request, token):
    try:
        user = tokens.read_token(token)
    except Exception:
        logger.exception('Could not check the reset link')
        messages.error(request, 'Something went wrong. Please try again in a moment.')
        return redirect('accounts:forgot_password')
    if user is None:
        return render(request, 'accounts/reset_password.html', {'invalid': True}, status=400)

    form = NewPasswordForm(request.POST if request.method == 'POST' else None, username=user['username'])
    if request.method == 'POST' and form.is_valid():
        try:
            repository.update_password(user['userid'], make_password(form.cleaned_data['password']))
        except Exception:
            logger.exception('Could not save the new password')
            form.add_error(None, 'Something went wrong. Please try again in a moment.')
        else:
            auth.log_out(request)  # also signs out every other device (the fingerprint changed)
            messages.success(request, 'Your password was changed. Please sign in.')
            return redirect('accounts:login')
    return render(request, 'accounts/reset_password.html', {'form': form, 'invalid': False})


# --- Change password (signed in) ----------------------------------------------
@login_required_custom
@require_http_methods(['GET', 'POST'])
def change_password(request):
    user = request.current_user
    form = ChangePasswordForm(request.POST if request.method == 'POST' else None, username=user['username'])
    if request.method == 'POST':
        limiter = RateLimiter('password_change', user['username'], get_client_ip(request),
                              settings.LOGIN_MAX_ATTEMPTS, settings.LOGIN_WINDOW_SECONDS)
        if limiter.is_locked():
            form.add_error(None, limiter.lock_message())
        elif form.is_valid():
            try:
                current_hash = repository.get_password_hash(user['userid'])
                if not check_password(form.cleaned_data['current_password'], current_hash):
                    limiter.register_failure()
                    form.add_error('current_password', 'Your current password is not correct.')
                elif form.cleaned_data['password'] == form.cleaned_data['current_password']:
                    form.add_error('password', 'Choose a password different from your current one.')
                else:
                    new_fp = repository.update_password(
                        user['userid'], make_password(form.cleaned_data['password']))
                    limiter.reset()
                    # this device stays signed in; every other device is signed out
                    request.session[SESSION_FINGERPRINT_KEY] = new_fp
                    request.session.cycle_key()
                    messages.success(request, 'Your password was changed. Other devices were signed out.')
                    return redirect('accounts:dashboard')
            except Exception:
                logger.exception('Could not change the password')
                form.add_error(None, 'Something went wrong. Please try again in a moment.')
    return render(request, 'accounts/change_password.html', {'form': form})


# --- Profiles -----------------------------------------------------------------
@login_required_custom
@require_safe
def profile(request, user_id=None):
    me = request.current_user
    user_id = user_id or me['userid']
    try:
        data = repository.get_profile(user_id)
        if data is None:
            raise Http404('No such user')
        is_me = user_id == me['userid']
        relation, request_id = ('self', None) if is_me else social_repository.get_relationship(me['userid'], user_id)
        blocked = False if is_me else is_blocked_between(me['userid'], user_id)
        access = profile_access(data, me['userid'], me['is_admin'], relation == 'friends', blocked)
        if access == 'missing':
            raise Http404('No such user')       # a block makes the profile look like it does not exist
        if access == 'limited':
            return render(request, 'accounts/profile_limited.html', {
                'p': data, 'relation': relation, 'request_id': request_id, 'next_url': request.get_full_path()})
        interests = repository.get_interest_names(user_id)
        shared = [] if is_me else repository.get_shared_interest_names(me['userid'], user_id)
        mutual_count, mutual_names = (0, []) if is_me else repository.mutual_friends(me['userid'], user_id)
        review_pager = paginate(ratings_repository.count_reviews(user_id), parse_page(request), REVIEWS_PER_PAGE)
        reviews = ratings_repository.list_reviews(user_id, review_pager.per_page, review_pager.offset)
        my_rating = None if is_me else ratings_repository.get_my_rating(me['userid'], user_id)
        can_rate = (not is_me) and ratings_repository.rating_blocker(me['userid'], user_id, local_now()) is None
    except Http404:
        raise
    except Exception:
        logger.exception('Could not load the profile')
        messages.error(request, 'Could not load that profile. Please try again.')
        return redirect('accounts:dashboard')
    return render(request, 'accounts/profile.html', {
        'p': data, 'interests': interests, 'shared': shared, 'is_me': is_me,
        'mutual_count': mutual_count, 'mutual_names': mutual_names,
        'relation': relation, 'request_id': request_id, 'next_url': request.get_full_path(),
        'reviews': reviews, 'review_pager': review_pager, 'my_rating': my_rating, 'can_rate': can_rate,
        'querystring': querystring_without_page(request),
    })


@login_required_custom
@require_http_methods(['GET', 'POST'])
def edit_profile(request):
    me = request.current_user
    try:
        current = repository.get_profile_for_edit(me['userid'])
        initial = {
            'bio': current['bio'], 'gender': current['gender'] or '',
            'city': str(current['city_code'] or ''), 'neighborhood': str(current['postal_code'] or ''),
            'interests': [str(i) for i in current['interest_ids']],
        }
        form = EditProfileForm(request.POST if request.method == 'POST' else None,
                               request.FILES if request.method == 'POST' else None, initial=initial)
        valid = request.method == 'POST' and form.is_valid()
    except Exception:
        logger.exception('Could not open the edit-profile page')
        messages.error(request, 'Something went wrong. Please try again in a moment.')
        return redirect('accounts:dashboard')

    if valid:
        data = form.cleaned_data
        try:
            repository.update_profile(
                me['userid'], data['bio'], data['gender'], int(data['city']), int(data['neighborhood']),
                [int(i) for i in data['interests']], getattr(form, 'processed_photo', None))
        except Exception:
            logger.exception('Could not save the profile')
            form.add_error(None, 'Something went wrong while saving. Please try again.')
        else:
            messages.success(request, 'Your profile was updated.')
            return redirect('accounts:profile')
    return render(request, 'accounts/edit_profile.html', {'form': form, 'has_avatar': current['has_avatar']})


@login_required_custom
@require_POST
def remove_avatar(request):
    try:
        repository.remove_avatar(request.current_user['userid'])
        messages.success(request, 'Your photo was removed.')
    except Exception:
        logger.exception('Could not remove the photo')
        messages.error(request, 'Could not remove your photo. Please try again.')
    return redirect('accounts:edit_profile')


@login_required_custom
@require_safe
def avatar(request, user_id):
    """Serve a stored photo. The ETag lets the browser re-use it until it changes."""
    try:
        meta = repository.get_avatar_etag(user_id)
        if meta is None:
            raise Http404('No photo')
        etag = f'"{meta[0]}"'
        if request.headers.get('If-None-Match') == etag:
            response = HttpResponseNotModified()
        else:
            data = repository.get_avatar_data(user_id)
            if data is None:
                raise Http404('No photo')
            response = HttpResponse(data, content_type=meta[1])
        response['ETag'] = etag
        response['Cache-Control'] = 'private, max-age=0, must-revalidate'
        return response
    except Http404:
        raise
    except Exception:
        logger.exception('Could not load the photo')
        return HttpResponse(status=500)


# --- Find people ---------------------------------------------------------------
@login_required_custom
@require_safe
def similar_interests(request):
    try:
        strategy, location, pager, rows = matching.find_people(
            request.current_user['userid'], request.GET.get('scope', ''), parse_page(request))
    except Exception:
        logger.exception('Could not load matches')
        messages.error(request, 'Could not load matches. Please try again.')
        return redirect('accounts:dashboard')
    return render(request, 'accounts/similar_interests.html', {
        'strategy': strategy, 'strategies': matching.STRATEGIES.values(), 'location': location,
        'pager': pager, 'rows': rows,
        'querystring': f'scope={strategy.scope}',
        'next_url': request.get_full_path(),
    })


# --- Privacy and blocked people -------------------------------------------------
@login_required_custom
@require_http_methods(['GET', 'POST'])
def privacy(request):
    me = request.current_user['userid']
    try:
        form = PrivacyForm(request.POST or None, initial=repository.get_privacy(me))
        if request.method == 'POST' and form.is_valid():
            repository.update_privacy(me, form.cleaned_data['profile_visibility'], form.cleaned_data['mail_from'],
                                      form.cleaned_data['searchable'])
            messages.success(request, 'Your privacy settings were saved.')
            return redirect('accounts:privacy')
        pager = paginate(social_repository.count_blocks(me), parse_page(request), BLOCKS_PER_PAGE)
        blocked = social_repository.list_blocks(me, pager.per_page, pager.offset)
    except Exception:
        logger.exception('Could not load or save the privacy settings')
        messages.error(request, 'Something went wrong. Please try again.')
        return redirect('accounts:dashboard')
    return render(request, 'accounts/privacy.html', {
        'form': form, 'blocked': blocked, 'pager': pager, 'querystring': querystring_without_page(request)})