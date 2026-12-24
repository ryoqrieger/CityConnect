from apps.core.components import BADGE_POLL_SECONDS

# Every page that belongs to the Settings menu item (it stays highlighted on all of them)
SETTINGS_VIEWS = frozenset({
    'accounts:settings', 'accounts:change_password', 'accounts:privacy', 'accounts:change_email',
    'accounts:verify_email_change', 'accounts:delete_account'})


def current_user(request):
    """Make the signed-in user and sidebar badge counts available in every template."""
    user = getattr(request, 'current_user', None)
    return {
        'current_user': user,
        'unread_mail': user['unread_mail'] if user else 0,
        'unread_notifications': user['unread_notifications'] if user else 0,
        'badge_poll_seconds': BADGE_POLL_SECONDS,
        'pending_requests': user['pending_requests'] if user else 0,
        'settings_active': getattr(getattr(request, 'resolver_match', None), 'view_name', '') in SETTINGS_VIEWS,
    }