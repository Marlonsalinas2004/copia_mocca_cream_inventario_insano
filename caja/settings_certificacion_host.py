"""Certificación SRI en un hosting HTTPS con su propia base SQLite."""

from .settings_produccion import *


HELADERIA_CAJA_SRI_PRUEBAS = True
SESSION_COOKIE_NAME = 'heladeria_sri_pruebas'
CSRF_COOKIE_NAME = 'csrf_heladeria_sri_pruebas'
WSGI_APPLICATION = 'caja.wsgi.application'
