import logging

from django.contrib import messages

from apps.accounts import repository
from apps.core.components import SESSION_FINGERPRINT_KEY, SESSION_USER_KEY

logger = logging.getLogger(__name__)


class CurrentUserMiddleware:
    """Sets request.current_user (a dict) or None on every request."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.current_user = self._load_user(request)
        return self.get_response(request)

    def _load_user(self, request):
        user_id = request.session.get(SESSION_USER_KEY)
        if user_id is None:
            return None
        try:
            user = repository.get_session_user(user_id)
        except Exception:
            # Database trouble must not log anyone out; treat as anonymous this once.
            logger.exception('Could not load the signed-in user')
            return None

        if user is None or user['is_restricted']:
            restricted = user is not None
            request.session.flush()
            if restricted:
                messages.error(request, 'Your account has been restricted. Please contact an administrator.')
            return None
        if user['pw_fp'] != request.session.get(SESSION_FINGERPRINT_KEY):
            request.session.flush()
            messages.info(request, 'Your password was changed. Please sign in again.')
            return None
        return user