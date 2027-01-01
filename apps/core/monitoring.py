"""
Error reporting with Sentry: when the live site hits an error, Sentry emails about it.

Off when SENTRY_DSN is empty. Privacy rule: a report says what broke and where in the code, never
who it happened to. No user, cookies, headers, form data, query strings, variable values or
database queries are sent, and email addresses, database details and password-reset links are
cut out of the text.
"""
import logging
import os
import re

import sentry_sdk
from sentry_sdk.integrations.logging import LoggingIntegration, ignore_logger_for_events

logger = logging.getLogger(__name__)

EMAIL = re.compile(r'[\w.+-]+@[\w-]+\.[\w.-]+')
# PostgreSQL error details quote the row, for example: Key (username)=(ria) already exists
DATABASE_DETAIL = re.compile(r'(DETAIL:|Key \().*', re.DOTALL)
RESET_LINK = re.compile(r'(/reset-password/)[^?#\s]+')

# the new Sentry package prints setup advice into the terminal; we do not need it
os.environ.setdefault('SENTRY_AGENT_HINTS', '0')

_waiting = False   # True when a report was made and not yet sent


def clean(text):
    text = DATABASE_DETAIL.sub('[removed]', text)
    text = EMAIL.sub('[email]', text)
    return RESET_LINK.sub(r'\1[removed]', text)


def scrub(event, hint=None):
    """The last check before a report leaves the server."""
    global _waiting
    for key in ('user', 'extra', 'breadcrumbs', 'server_name'):
        event.pop(key, None)
    request = event.get('request')
    if request:
        event['request'] = {'method': request.get('method', ''), 'url': clean(request.get('url', ''))}
    for error in (event.get('exception') or {}).get('values') or []:
        if error.get('value'):
            error['value'] = clean(str(error['value']))
        for frame in (error.get('stacktrace') or {}).get('frames') or []:
            frame.pop('vars', None)
    entry = event.get('logentry')
    if entry:
        # keep the fixed message ("Could not send to %s"), drop the values that filled it in
        entry.pop('params', None)
        entry.pop('formatted', None)
        entry['message'] = clean(str(entry.get('message', '')))
    if event.get('message'):
        event['message'] = clean(str(event['message']))
    _waiting = True
    return event


def start(dsn, **extra):
    """Turn reporting on. Returns True when it is on."""
    if not dsn:
        return False
    try:
        sentry_sdk.init(
            dsn=dsn,
            environment=os.environ.get('VERCEL_ENV', 'local'),   # set by Vercel itself
            data_collection={
                'user_info': False,
                'cookies': {'mode': 'off'},
                'url_query_params': {'mode': 'off'},
                'http_bodies': [],
                'database_query_data': False,
                'stack_frame_variables': False,
            },
            max_request_body_size='never',
            before_send=scrub,
            before_breadcrumb=lambda crumb, hint: None,
            auto_session_tracking=False,
            # Most errors here are caught and logged so the page can show a friendly message,
            # so logged errors must be reported too, not only crashes.
            integrations=[LoggingIntegration(level=None, event_level=logging.ERROR, breadcrumb_level=None)],
            **extra,
        )
    except Exception:
        # a mistyped value must not take the website down
        logger.warning('SENTRY_DSN is not valid, so error reporting is off.')
        return False
    ignore_logger_for_events('django.security.DisallowedHost')   # bots guessing addresses, not our bug
    return True


def stop():
    sentry_sdk.init()


class SendReportsMiddleware:
    """
    Vercel pauses the server as soon as a page has been answered, which would strand a report that
    is still being sent in the background. So when one was made, wait (briefly) for it to leave.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        global _waiting
        response = self.get_response(request)
        if _waiting:
            _waiting = False
            sentry_sdk.flush(timeout=2)
        return response