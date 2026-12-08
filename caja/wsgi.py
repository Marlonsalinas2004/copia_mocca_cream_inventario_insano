import os

from django.core.wsgi import get_wsgi_application


os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'caja.settings_produccion')
application = get_wsgi_application()
