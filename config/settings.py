"""Django settings for the Gambling Finance Tracker (`config`) project.

Environment-driven configuration switches cleanly between local development and
Render production without code changes:
  - Local development (default when env vars are unset):
      * DEBUG=True
      * SQLite database at BASE_DIR / 'db.sqlite3'
      * Fallback development SECRET_KEY
      * Localhost/127.0.0.1 in ALLOWED_HOSTS
  - Render production (when Render + Neon env vars are set):
      * DEBUG=False (enables HTTPS proxy header + secure session/CSRF cookies)
      * SECRET_KEY read from environment
      * RENDER_EXTERNAL_HOSTNAME automatically added to ALLOWED_HOSTS and
        CSRF_TRUSTED_ORIGINS (plus optional comma-separated ALLOWED_HOSTS)
      * DATABASE_URL configures Neon PostgreSQL via dj-database-url with SSL
        and persistent connection health checks
      * WhiteNoise serves compressed, hashed static files from STATIC_ROOT
"""

import os
from pathlib import Path

import dj_database_url

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Security & Environment Switching
# ---------------------------------------------------------------------------

# In production on Render, set SECRET_KEY as an environment variable.
# Locally, fall back to a non-production key so development works out of the box.
SECRET_KEY = os.environ.get(
    'SECRET_KEY',
    'django-insecure-local-dev-key-change-in-prod',
)

# Defaults to True locally; set DEBUG=False in Render's environment variables.
DEBUG = os.environ.get('DEBUG', 'True').lower() == 'true'

# Allow local development hosts by default, then append Render's injected
# hostname and any optional comma-separated custom domains from ALLOWED_HOSTS.
ALLOWED_HOSTS: list[str] = ['localhost', '127.0.0.1']

RENDER_EXTERNAL_HOSTNAME = os.environ.get('RENDER_EXTERNAL_HOSTNAME', '').strip()
if RENDER_EXTERNAL_HOSTNAME and RENDER_EXTERNAL_HOSTNAME not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(RENDER_EXTERNAL_HOSTNAME)

EXTRA_ALLOWED_HOSTS = os.environ.get('ALLOWED_HOSTS', '')
for host in EXTRA_ALLOWED_HOSTS.split(','):
    cleaned_host = host.strip()
    if cleaned_host and cleaned_host not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(cleaned_host)

# Trust Render's HTTPS origin for CSRF checks on login and POST/DELETE API calls.
CSRF_TRUSTED_ORIGINS: list[str] = []
if RENDER_EXTERNAL_HOSTNAME:
    CSRF_TRUSTED_ORIGINS.append(f'https://{RENDER_EXTERNAL_HOSTNAME}')

# Render terminates TLS at its reverse proxy and forwards requests over HTTP
# with X-Forwarded-Proto: https. Enforce secure cookies when DEBUG is False.
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True


# ---------------------------------------------------------------------------
# Application Definition
# ---------------------------------------------------------------------------

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'tracker',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    # WhiteNoise serves collected static files directly from Gunicorn on Render.
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
# When DATABASE_URL is set (Render production), connect to Neon PostgreSQL with
# SSL required and connection health checks enabled. When unset (local dev),
# fall back seamlessly to the local SQLite database file.

DATABASE_URL = os.environ.get('DATABASE_URL', '').strip()
if DATABASE_URL:
    DATABASES = {
        'default': dj_database_url.config(
            default=DATABASE_URL,
            conn_max_age=600,
            conn_health_checks=True,
            ssl_require=True,
        )
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }


# ---------------------------------------------------------------------------
# Password Validation
# ---------------------------------------------------------------------------

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


# ---------------------------------------------------------------------------
# Internationalization
# ---------------------------------------------------------------------------

LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'UTC'

USE_I18N = True

USE_TZ = True


# ---------------------------------------------------------------------------
# Static Files (WhiteNoise)
# ---------------------------------------------------------------------------
# `manage.py collectstatic` gathers static assets into STATIC_ROOT, and
# WhiteNoise's CompressedManifestStaticFilesStorage compresses and content-hashes
# them for long-lived browser caching in production.

STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

STORAGES = {
    'default': {
        'BACKEND': 'django.core.files.storage.FileSystemStorage',
    },
    'staticfiles': {
        'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage',
    },
}


# ---------------------------------------------------------------------------
# Authentication & Public Dashboard Settings
# ---------------------------------------------------------------------------

LOGIN_URL = 'login'
LOGIN_REDIRECT_URL = 'dashboard'
LOGOUT_REDIRECT_URL = 'login'

# Public read-only dashboard owner:
# Unauthenticated visitors see this user's read-only stats, graph, and sessions.
PUBLIC_DASHBOARD_USERNAME = 'lrbailey58'


# ---------------------------------------------------------------------------
# Django REST Framework
# ---------------------------------------------------------------------------
# Require an authenticated Django session cookie by default; individual
# public read-only API views explicitly override permissions with AllowAny.

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
}


# ---------------------------------------------------------------------------
# Email
# ---------------------------------------------------------------------------

MAILERS = {
    'default': {
        'BACKEND': 'django.core.mail.backends.console.EmailBackend',
    },
}
