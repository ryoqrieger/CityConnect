from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_safe


def health(request):
    """Tiny liveness check: confirms Django is up (does not touch the database)."""
    return HttpResponse('ok', content_type='text/plain')


@require_safe
def home(request):
    if request.current_user:
        return redirect('accounts:dashboard')
    return render(request, 'core/home.html')


@require_safe
def about(request):
    return render(request, 'core/about.html')