from django.http import HttpResponse


def health(request):
    """Tiny liveness check: confirms Django is up (does not touch the database)."""
    return HttpResponse('ok', content_type='text/plain')