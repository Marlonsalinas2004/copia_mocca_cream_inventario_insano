import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from .settings import *


def variable_obligatoria(nombre):
    valor = os.environ.get(nombre, '').strip()
    if not valor:
        raise ImproperlyConfigured(f'Define {nombre} en el entorno del servidor.')
    return valor


DEBUG = False
SECRET_KEY = variable_obligatoria('HELADERIA_SECRET_KEY')
ALLOWED_HOSTS = [host.strip() for host in variable_obligatoria('HELADERIA_HOSTS').split(',') if host.strip()]
if not ALLOWED_HOSTS or '*' in ALLOWED_HOSTS:
    raise ImproperlyConfigured('HELADERIA_HOSTS debe indicar los nombres del servidor.')

base_operativa = Path(variable_obligatoria('HELADERIA_DB'))
if not base_operativa.is_absolute():
    raise ImproperlyConfigured('HELADERIA_DB debe ser una ruta absoluta en el almacenamiento persistente.')
DATABASES = {
    'default': {
        **DATABASES['default'],
        'NAME': base_operativa,
        'OPTIONS': {**DATABASES['default']['OPTIONS'], 'timeout': 20},
    },
}

HELADERIA_CONFIGURACION_INICIAL_WEB = False
STATIC_ROOT = BASE_DIR / 'staticfiles'
# WhiteNoise sirve los archivos estáticos desde el mismo proceso de Django (sin Nginx).
MIDDLEWARE = [MIDDLEWARE[0], 'whitenoise.middleware.WhiteNoiseMiddleware', *MIDDLEWARE[1:]]
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage'},
}
SECURE_SSL_REDIRECT = True
SECURE_HSTS_SECONDS = 3600
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
if os.environ.get('HELADERIA_PROXY_HTTPS') == '1':
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
