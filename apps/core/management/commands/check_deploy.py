"""
python manage.py check_deploy

Reads the settings the app is running with (your .env, or Vercel's environment variables) and
reports anything unsafe for a live website. Run it with the Vercel values before every deploy.
Exit code 1 = at least one FAIL. WARN lines are advice.
"""
import json
from pathlib import Path
from urllib.parse import urlparse

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

WEAK_WORDS = ('test', 'change', 'paste', 'secret', 'password', 'example', 'django-insecure', '12345')
LOCAL_HOSTS = ('localhost', '127.0.0.1', '::1', '')


def run_checks(conf):
    """Return a list of (level, message). `conf` is any object with Django-style settings attributes."""
    results = []

    def add(ok, level, good, bad):
        results.append(('OK' if ok else level, good if ok else bad))

    add(not conf.DEBUG, 'FAIL', 'DEBUG is off.', 'DEBUG is on. Set DEBUG=False (it shows secrets in error pages).')
    key = conf.SECRET_KEY
    strong = len(key) >= 50 and len(set(key)) >= 15 and not any(w in key.lower() for w in WEAK_WORDS)
    add(strong, 'FAIL', 'SECRET_KEY looks strong.',
        'SECRET_KEY is weak (needs 50+ random characters and no words like "test" or "change"). '
        'Make one with: python -c "import secrets; print(secrets.token_hex(50))"')
    hosts = list(conf.ALLOWED_HOSTS)
    add(bool(hosts) and '*' not in hosts, 'FAIL', 'ALLOWED_HOSTS lists your domain(s).',
        'ALLOWED_HOSTS is empty or contains "*". List your real domain, for example your-app.vercel.app')
    add(not any(h in LOCAL_HOSTS for h in hosts) or not hosts, 'WARN', 'ALLOWED_HOSTS has no local names.',
        'ALLOWED_HOSTS still contains localhost/127.0.0.1. Harmless, but remove them for production.')
    origins = list(conf.CSRF_TRUSTED_ORIGINS)
    add(bool(origins) and all(o.startswith('https://') for o in origins), 'FAIL',
        'CSRF_TRUSTED_ORIGINS uses https addresses.',
        'CSRF_TRUSTED_ORIGINS must list your site with https://, for example https://your-app.vercel.app')
    add(conf.SESSION_COOKIE_SECURE and conf.CSRF_COOKIE_SECURE, 'FAIL', 'Cookies are https-only.',
        'Cookies are not marked secure (this happens when DEBUG is on).')
    add(getattr(conf, 'SECURE_HSTS_SECONDS', 0) > 0, 'WARN', 'HSTS is on.', 'HSTS is off (happens when DEBUG is on).')

    host = urlparse(conf.DATABASE_URL).hostname or ''
    if host in LOCAL_HOSTS:
        results.append(('FAIL', 'DATABASE_URL points to a database on this computer. Use your Neon connection string.'))
    else:
        add('sslmode=require' in conf.DATABASE_URL, 'FAIL', 'DATABASE_URL uses an encrypted (sslmode=require) connection.',
            'DATABASE_URL must end with ?sslmode=require for Neon.')
    add(conf.EMAIL_BACKEND.endswith('smtp.EmailBackend'), 'FAIL', 'Email is sent through SMTP.',
        'EMAIL_BACKEND must be django.core.mail.backends.smtp.EmailBackend, or no real emails are sent.')
    add(bool(conf.EMAIL_HOST_USER and conf.EMAIL_HOST_PASSWORD), 'FAIL', 'Email login is filled in.',
        'EMAIL_HOST_USER / EMAIL_HOST_PASSWORD are empty, so signup codes cannot be sent.')
    level = str(conf.LOGGING['root']['level']).upper()
    add(level in ('WARNING', 'ERROR', 'INFO'), 'WARN', f'LOG_LEVEL is {level}.',
        f'LOG_LEVEL is {level}; use WARNING or INFO so real errors reach the Vercel logs.')
    add('whitenoise' in conf.STORAGES['staticfiles']['BACKEND'], 'FAIL', 'Static files are served by WhiteNoise.',
        'STORAGES["staticfiles"] must use WhiteNoise so CSS and JS load on Vercel.')
    add(bool(getattr(conf, 'SENTRY_DSN', '')), 'WARN', 'Error reporting (Sentry) is on.',
        'SENTRY_DSN is empty, so nobody is told when the live site has an error.')
    results.append(_check_static_files(conf))
    return results


def _check_static_files(conf):
    """The collected static files (staticfiles/) are what Vercel serves, so they must be complete and current."""
    root = Path(conf.STATIC_ROOT)
    manifest = root / 'staticfiles.json'
    if not manifest.exists():
        return ('FAIL', 'Static files are not collected. Run: python manage.py collectstatic --noinput')
    try:
        collected = json.loads(manifest.read_text(encoding='utf-8'))['paths']
    except (ValueError, KeyError, OSError):
        return ('FAIL', 'staticfiles/staticfiles.json is unreadable. Run: python manage.py collectstatic --noinput')
    missing = []
    for folder in conf.STATICFILES_DIRS:
        folder = Path(folder)
        for path in folder.rglob('*'):
            if path.is_file():
                name = path.relative_to(folder).as_posix()
                if name not in collected or not (root / collected[name]).exists():
                    missing.append(name)
    if missing:
        shown = ', '.join(sorted(missing)[:5])
        return ('FAIL', f'{len(missing)} static file(s) are not collected yet ({shown}). '
                        'Run: python manage.py collectstatic --noinput')
    return ('OK', f'All {len(collected)} static files are collected.')


class Command(BaseCommand):
    help = 'Check that the current settings are safe for a live deployment.'

    def handle(self, *args, **options):
        results = run_checks(settings)
        style = {'OK': self.style.SUCCESS, 'WARN': self.style.WARNING, 'FAIL': self.style.ERROR}
        for level, message in results:
            self.stdout.write(style[level](f'[{level:<4}] {message}'))
        fails = sum(1 for level, _ in results if level == 'FAIL')
        warns = sum(1 for level, _ in results if level == 'WARN')
        self.stdout.write(f'\n{fails} problem(s), {warns} warning(s).')
        if fails:
            raise CommandError('Not ready for deployment. Fix the FAIL lines above.')
        self.stdout.write(self.style.SUCCESS('Ready for deployment.'))