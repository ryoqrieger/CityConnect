"""
CityConnect - Django settings.

Rule: every value that can differ between machines (secrets, hosts, database,
time zone, timeouts) is read from the environment / .env file with NO fallback.
If a variable is missing, python-decouple raises UndefinedValueError and the
app refuses to start, so a mis-configured deploy fails loudly, not silently.
"""
from pathlib import Path

import dj_database_url
from decouple import Csv, config

BASE_DIR = Path(__file__).resolve().parent.parent  # = project root

# ---------------------------------------------------------------------------
# Core
# ---------------------------------------------------------------------------
SECRET_KEY = config('SECRET_KEY')
DEBUG = config('DEBUG', cast=bool)
ALLOWED_HOSTS = config('ALLOWED_HOSTS', cast=Csv())
CSRF_TRUSTED_ORIGINS = config('CSRF_TRUSTED_ORIGINS', cast=Csv())

ROOT_URLCONF = 'config.urls'
WSGI_APPLICATION = 'config.wsgi.application'

# ---------------------------------------------------------------------------
# Applications
# CityConnect has no Django models: all app data lives in tables created by
# schema/schema.sql and is read/written with parameterised psycopg2 queries.
# Django's own apps are used only for sessions (a signed cookie, no table needed), messages and static files.
# ---------------------------------------------------------------------------
INSTALLED_APPS = [
    'django.contrib.sessions',
    'django.contrib.messages',
    'whitenoise.runserver_nostatic',  # must come before staticfiles
    'django.contrib.staticfiles',
    'apps.core',
    'apps.accounts',
    'apps.social',
    'apps.mail',
    'apps.notifications',
    'apps.ratings',
    'apps.groups',
    'apps.events',
    'apps.reports',
    'apps.adminpanel',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',  # must be second
    'apps.core.monitoring.SendReportsMiddleware',  # lets an error report leave before the server pauses
    'apps.core.middleware.RequestConnectionMiddleware',  # one database connection per request
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'apps.accounts.middleware.CurrentUserMiddleware',  # must come after sessions + messages
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'apps.core.middleware.SecurityHeadersMiddleware',  # CSP + Permissions-Policy
]

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.messages.context_processors.messages',
                'apps.core.context_processors.current_user',
            ],
        },
    },
]

# ---------------------------------------------------------------------------
# Database
# Django itself only needs the DB for the session table and the cache table
# (created once with `migrate` and `createcachetable`). App data goes through
# apps/core/db.py, which connects with the same DATABASE_URL.
# ---------------------------------------------------------------------------
DATABASE_URL = config('DATABASE_URL')

DATABASES = {
    'default': dj_database_url.parse(
        DATABASE_URL,
        conn_max_age=config('DB_CONN_MAX_AGE', cast=int),
    )
}

# Cache is stored in the database so login rate-limiting works across
# serverless instances (an in-memory cache would reset on every cold start).
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.db.DatabaseCache',
        'LOCATION': 'django_cache',
    }
}

# ---------------------------------------------------------------------------
# Sessions & security
# ---------------------------------------------------------------------------
# Sessions live in a signed cookie, so a click does not need a database query for them.
# The cookie is signed (cannot be changed) but not secret. It holds only the user id, a
# password fingerprint and the unfinished signup (already hashed). Everything that must be
# checked server-side (restricted, admin, password changed) is re-read from the database.
SESSION_ENGINE = 'django.contrib.sessions.backends.signed_cookies'
SESSION_COOKIE_AGE = config('SESSION_COOKIE_AGE', cast=int)
SESSION_COOKIE_HTTPONLY = True

# Login rate limit: after this many wrong passwords for one username from one
# IP address, further attempts are blocked until the window has passed.
LOGIN_MAX_ATTEMPTS = config('LOGIN_MAX_ATTEMPTS', cast=int)
LOGIN_WINDOW_SECONDS = config('LOGIN_WINDOW_SECONDS', cast=int)

# Email (verification codes, welcome and password-reset emails).
# Locally use the console backend: emails are printed in the terminal instead of sent.
EMAIL_BACKEND = config('EMAIL_BACKEND')
EMAIL_HOST = config('EMAIL_HOST')
EMAIL_PORT = config('EMAIL_PORT', cast=int)
EMAIL_USE_TLS = config('EMAIL_USE_TLS', cast=bool)
EMAIL_HOST_USER = config('EMAIL_HOST_USER')
EMAIL_HOST_PASSWORD = config('EMAIL_HOST_PASSWORD')
DEFAULT_FROM_EMAIL = config('DEFAULT_FROM_EMAIL')

# Signup verification code
OTP_EXPIRY_MINUTES = config('OTP_EXPIRY_MINUTES', cast=int)
OTP_RESEND_COOLDOWN_MINUTES = config('OTP_RESEND_COOLDOWN_MINUTES', cast=int)

# Password-reset links stop working after this many minutes (Django wants seconds)
PASSWORD_RESET_TIMEOUT = config('PASSWORD_RESET_TIMEOUT_MINUTES', cast=int) * 60

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
        'OPTIONS': {'min_length': 8},
    },
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# Browser-side protections (always on)
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'
X_FRAME_OPTIONS = 'DENY'
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'
CSRF_FAILURE_VIEW = 'apps.core.views.csrf_failure'

if not DEBUG:
    SECURE_HSTS_SECONDS = 31536000  # tell browsers to use https only (1 year)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = False
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    # SECURE_SSL_REDIRECT must stay False: Vercel terminates SSL at the edge.
    SECURE_SSL_REDIRECT = False

# ---------------------------------------------------------------------------
# Internationalisation
# ---------------------------------------------------------------------------
LANGUAGE_CODE = 'en-us'
TIME_ZONE = config('TIME_ZONE')
USE_I18N = True
USE_TZ = True

# ---------------------------------------------------------------------------
# Static files (WhiteNoise)
# User uploads are NOT written to disk (Vercel's filesystem is read-only);
# avatars are stored in the database instead.
# ---------------------------------------------------------------------------
STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {
        'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage',
    },
}

# ---------------------------------------------------------------------------
# Error reporting (Sentry). Empty = off. Started in apps/core/apps.py.
# ---------------------------------------------------------------------------
SENTRY_DSN = config('SENTRY_DSN')

# ---------------------------------------------------------------------------
# Logging - errors are logged server-side; users only ever see generic text.
# ---------------------------------------------------------------------------
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'simple': {'format': '[{levelname}] {name}: {message}', 'style': '{'},
    },
    'handlers': {
        'console': {'class': 'logging.StreamHandler', 'formatter': 'simple'},
    },
    'root': {
        'handlers': ['console'],
        'level': config('LOG_LEVEL'),
    },
}