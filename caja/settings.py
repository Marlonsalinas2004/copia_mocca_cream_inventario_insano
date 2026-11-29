import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.environ.get('HELADERIA_SECRET_KEY', 'clave-local-solo-para-demostracion')
DEBUG = True
ALLOWED_HOSTS = os.environ.get('HELADERIA_HOSTS', 'localhost,127.0.0.1').split(',')
ROOT_URLCONF = 'caja.urls'
INSTALLED_APPS = ['django.contrib.staticfiles', 'caja']
MIDDLEWARE = ['django.middleware.security.SecurityMiddleware', 'django.contrib.sessions.middleware.SessionMiddleware',
              'django.middleware.csrf.CsrfViewMiddleware']
SESSION_ENGINE = 'django.contrib.sessions.backends.signed_cookies'
TEMPLATES = [{'BACKEND': 'django.template.backends.django.DjangoTemplates', 'APP_DIRS': True}]
DATABASES = {'default': {
    'ENGINE': 'django.db.backends.sqlite3',
    'NAME': os.environ.get('HELADERIA_DB', BASE_DIR / 'db.sqlite3'),
    'OPTIONS': {'transaction_mode': 'IMMEDIATE'},
}}
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
STATIC_URL = '/static/'
LANGUAGE_CODE = 'es-ec'
TIME_ZONE = 'America/Guayaquil'
USE_TZ = True
