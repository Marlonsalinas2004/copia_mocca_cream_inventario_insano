import os

from django.conf import settings
from django.core.wsgi import get_wsgi_application


os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'caja.settings_produccion')
application = get_wsgi_application()

if settings.HELADERIA_CAJA_SRI_PRUEBAS:
    from .firma_automatica import activar_firma_al_arrancar

    activar_firma_al_arrancar()
