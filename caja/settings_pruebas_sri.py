"""Caja de certificación SRI con una copia local independiente."""

from django.core.exceptions import ImproperlyConfigured

from .settings import *


BASE_ENSAYO = BASE_DIR / 'moccacream-sri-pruebas.sqlite3'
if not BASE_ENSAYO.is_file():
    raise ImproperlyConfigured('Prepara la copia moccacream-sri-pruebas.sqlite3 antes de abrir la caja de certificación.')

DATABASES = {'default': {**DATABASES['default'], 'NAME': BASE_ENSAYO}}
SESSION_COOKIE_NAME = 'heladeria_sri_pruebas'
CSRF_COOKIE_NAME = 'csrf_heladeria_sri_pruebas'
HELADERIA_CAJA_SRI_PRUEBAS = True
WSGI_APPLICATION = 'caja.wsgi.application'
