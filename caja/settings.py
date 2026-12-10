import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.environ.get('HELADERIA_SECRET_KEY', 'moccacream-desarrollo-local')
DEBUG = True
ALLOWED_HOSTS = os.environ.get('HELADERIA_HOSTS', 'localhost,127.0.0.1').split(',')
ROOT_URLCONF = 'caja.urls'
INSTALLED_APPS = ['django.contrib.sessions', 'django.contrib.staticfiles', 'caja']
MIDDLEWARE = ['django.middleware.security.SecurityMiddleware', 'django.contrib.sessions.middleware.SessionMiddleware',
              'django.middleware.csrf.CsrfViewMiddleware', 'django.middleware.clickjacking.XFrameOptionsMiddleware',
              'caja.middleware.SesionOperador']
# Sesiones en la base de datos: se pueden revocar al salir, al cambiar la clave o al desactivar un operador.
SESSION_ENGINE = 'django.contrib.sessions.backends.db'
SESSION_COOKIE_AGE = 12 * 60 * 60
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
HELADERIA_CONFIGURACION_INICIAL_WEB = True

# Correo saliente (recuperación de claves). Sin servidor configurado, los correos se muestran en la consola.
EMAIL_HOST = os.environ.get('HELADERIA_CORREO_HOST', '')
EMAIL_PORT = int(os.environ.get('HELADERIA_CORREO_PUERTO', '587'))
EMAIL_HOST_USER = os.environ.get('HELADERIA_CORREO_USUARIO', '')
EMAIL_HOST_PASSWORD = os.environ.get('HELADERIA_CORREO_CLAVE', '')
EMAIL_USE_TLS = EMAIL_PORT == 587
EMAIL_USE_SSL = EMAIL_PORT == 465
EMAIL_TIMEOUT = 15
DEFAULT_FROM_EMAIL = os.environ.get('HELADERIA_CORREO_REMITENTE', '') or EMAIL_HOST_USER or 'MoccaCream <no-responder@localhost>'
EMAIL_BACKEND = ('django.core.mail.backends.smtp.EmailBackend' if EMAIL_HOST
                 else 'django.core.mail.backends.console.EmailBackend')
HELADERIA_CORREO_ACTIVO = bool(EMAIL_HOST)
HELADERIA_CAJA_SRI_PRUEBAS = False
# Minutos sin actividad antes de cerrar la sesión del operador. 0 (predeterminado) = sin límite por inactividad.
HELADERIA_INACTIVIDAD_MINUTOS = int(os.environ.get('HELADERIA_INACTIVIDAD_MINUTOS', '0'))
TEMPLATES = [{'BACKEND': 'django.template.backends.django.DjangoTemplates', 'APP_DIRS': True,
              'OPTIONS': {'context_processors': ['django.template.context_processors.request',
                                                  'caja.permisos.contexto_plantillas']}}]
DATABASES = {'default': {
    'ENGINE': 'django.db.backends.sqlite3',
    'NAME': os.environ.get('HELADERIA_DB', BASE_DIR / 'moccacream.sqlite3'),
    'OPTIONS': {'transaction_mode': 'IMMEDIATE'},
}}
HELADERIA_RESPALDO_ANTERIOR = os.environ.get('HELADERIA_RESPALDO_ANTERIOR')
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
STATIC_URL = '/static/'
LANGUAGE_CODE = 'es-ec'
TIME_ZONE = 'America/Guayaquil'
USE_TZ = True

if 'test' in sys.argv[1:2]:
    # Solo en las pruebas: un hash rápido para no esperar el cálculo de PBKDF2 en cada ingreso.
    PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']
