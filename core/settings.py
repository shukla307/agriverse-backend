"""
Agriverse backend settings.

Everything that differs between your Mac and the live server comes from
environment variables (.env locally, the Render dashboard in production).
See .env.example for the list of names. Values are never committed.
"""

import os
from datetime import timedelta
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env_bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes"}


# --- Core -------------------------------------------------------------------

DEBUG = env_bool("DEBUG", False)

SECRET_KEY = os.environ.get("SECRET_KEY", "")
if not SECRET_KEY:
    if DEBUG:
        # Only for local development. Production refuses to start without a real key.
        SECRET_KEY = "dev-only-insecure-key-never-use-in-production"
    else:
        raise ImproperlyConfigured("SECRET_KEY must be set when DEBUG is off.")

if DEBUG:
    # Lets the Android emulator (10.0.2.2) and a phone on your Wi-Fi reach your Mac.
    ALLOWED_HOSTS = ["*"]
else:
    ALLOWED_HOSTS = [h.strip() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()]
    # Render sets this to the service's own <name>.onrender.com address (its health check uses it too).
    if render_host := os.environ.get("RENDER_EXTERNAL_HOSTNAME", "").strip():
        ALLOWED_HOSTS.append(render_host)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "accounts",
    "catalog",
    "listings",
    "bookings",
    "notifications",
    "pages",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
# No CORS middleware: a mobile app doesn't need it, and "allow all" only helped other websites.

ROOT_URLCONF = "core.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "core.wsgi.application"

# --- Database (PostgreSQL only: the booking safety rules need it) ------------

if not os.environ.get("DATABASE_URL"):
    raise ImproperlyConfigured(
        "DATABASE_URL is not set. Locally: DATABASE_URL=postgres:///agriverse_dev in .env"
    )
DATABASES = {"default": dj_database_url.config(conn_max_age=60)}

# --- Users and passwords -----------------------------------------------------

AUTH_USER_MODEL = "accounts.User"

# Farmers never get a password (OTP only). These rules apply to admin staff passwords.
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# --- Firebase ----------------------------------------------------------------

# Checking a Firebase login token only needs the project ID (not a secret).
FIREBASE_PROJECT_ID = os.environ.get("FIREBASE_PROJECT_ID", "agriverse-main")
# Where the app uploads photos (Firebase Storage, region asia-south1). PATCH /api/me/
# only accepts photo links that point into this bucket. See firebase/storage.rules in the app repo.
FIREBASE_STORAGE_BUCKET = os.environ.get("FIREBASE_STORAGE_BUCKET", f"{FIREBASE_PROJECT_ID}.firebasestorage.app")
# Sending pushes (Phase 5 slice 7) DOES need a secret: a service-account JSON file kept OUTSIDE git, allowed to
# send pushes only. Its path goes in .env (locally) or is a Render secret file. Empty = pushes are off.
FIREBASE_CREDENTIALS_PATH = os.environ.get("FIREBASE_CREDENTIALS_PATH", "").strip()

# Phase 6 slice 2 (decision §24): a SECOND, narrow key (Firebase Authentication Admin + object admin on our bucket
# only) to delete a deleted person's Firebase login and Storage files. Empty = that cleanup waits (accounts/firebase_cleanup.py).
FIREBASE_ADMIN_CREDENTIALS_PATH = os.environ.get("FIREBASE_ADMIN_CREDENTIALS_PATH", "").strip()

# Profile "मदद के लिए फ़ोन करें" (GET /api/app-config/). Empty = the app hides the row. Moves into admin in Phase 6 slice 5.
SUPPORT_PHONE = os.environ.get("SUPPORT_PHONE", "").strip()

# The public pages (privacy policy, terms, delete-account; Phase 6 slice 3). The owner's details from decision §24.
SITE_OWNER_NAME = os.environ.get("SITE_OWNER_NAME", "Kshitiza Shukla")
SITE_CONTACT_EMAIL = os.environ.get("SITE_CONTACT_EMAIL", "kshitizashukla001@gmail.com")
SITE_PHONE = os.environ.get("SITE_PHONE", "+91 93358 78887")  # shown on the pages even where the app has no SUPPORT_PHONE yet
SITE_POLICY_UPDATED = "7 दिसंबर 2026 / 7 December 2026"  # change it whenever the policy or terms text changes

# --- REST API ----------------------------------------------------------------

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.IsAuthenticated",),
    "DEFAULT_RENDERER_CLASSES": ("rest_framework.renderers.JSONRenderer",),
    "EXCEPTION_HANDLER": "core.errors.api_exception_handler",
    "DEFAULT_THROTTLE_CLASSES": (
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
        "rest_framework.throttling.ScopedRateThrottle",
    ),
    "DEFAULT_THROTTLE_RATES": {
        "anon": "120/hour",
        "user": "600/hour",
        "auth_firebase": "10/hour",
        "token_refresh": "60/hour",
        "photos": "30/hour",
        "bookings": "30/hour",  # POST /api/bookings/ only (sending requests)
    },
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=30),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=365),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": False,
    "AUTH_HEADER_TYPES": ("Bearer",),
}

# --- Time and language -------------------------------------------------------

LANGUAGE_CODE = "hi"
TIME_ZONE = "Asia/Kolkata"  # only for display (e.g. admin); the database always stores UTC
USE_I18N = True
USE_TZ = True

# --- Static files ------------------------------------------------------------

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Production safety -------------------------------------------------------

if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30
    SECURE_CONTENT_TYPE_NOSNIFF = True

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
