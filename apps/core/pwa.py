"""
The "installable app" pieces: the web app manifest, the service worker and the offline page.

Privacy rule: the only things ever saved on a device are design files (CSS, scripts, fonts, icons)
and the offline page, which is the same for everybody. Pages with people's data are never saved.
"""
import hashlib
import json
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.http import require_safe

SERVICE_WORKER_SOURCE = Path(__file__).with_name('sw.js')

# What the offline page needs to look right
OFFLINE_ASSETS = (
    'css/site.css',
    'js/theme.js', 'js/layout.js', 'js/prefetch.js', 'js/pwa.js',
    'fonts/space-grotesk-400.woff2', 'fonts/space-grotesk-600.woff2', 'fonts/space-grotesk-700.woff2',
    'img/favicon.svg',
)


@require_safe
def manifest(request):
    """Tells the phone or computer the app's name, colours and icons."""
    def icon(name, size, purpose='any'):
        return {'src': static(f'img/{name}'), 'sizes': f'{size}x{size}', 'type': 'image/png', 'purpose': purpose}

    return JsonResponse({
        'id': '/',
        'name': 'CityConnect',
        'short_name': 'CityConnect',
        'description': 'Meet people, join groups and go to events in your city.',
        'start_url': '/',
        'scope': '/',
        'display': 'standalone',
        'background_color': '#F5F0E8',
        'theme_color': '#FFB800',
        'icons': [icon('icon-192.png', 192), icon('icon-512.png', 512),
                  icon('icon-maskable-512.png', 512, 'maskable')],
    }, content_type='application/manifest+json')


@require_safe
def service_worker(request):
    """
    Served from the site root so it may look after every page. The settings are written above the
    code; they change whenever a design file or the offline page changes, so browsers update themselves.
    """
    assets = [static(name) for name in OFFLINE_ASSETS]
    offline_html = render_to_string('offline.html', {'current_user': None})
    version = hashlib.sha256((offline_html + '|'.join(assets)).encode()).hexdigest()[:12]
    config = {'version': version, 'offlineUrl': reverse('core:offline'), 'staticUrl': settings.STATIC_URL, 'assets': assets}
    body = f'var CONFIG = {json.dumps(config)};\n' + SERVICE_WORKER_SOURCE.read_text(encoding='utf-8')
    response = HttpResponse(body, content_type='text/javascript; charset=utf-8')
    response['Cache-Control'] = 'no-cache'
    return response


@require_safe
def offline(request):
    """Shown by the service worker when there is no internet. Never contains anyone's details."""
    return render(request, 'offline.html', {'current_user': None})