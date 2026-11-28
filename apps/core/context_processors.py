def current_user(request):
    """Make the signed-in user and sidebar badge counts available in every template."""
    user = getattr(request, 'current_user', None)
    return {
        'current_user': user,
        'unread_messages': user['unread_messages'] if user else 0,
        'unread_notifications': user['unread_notifications'] if user else 0,
    }