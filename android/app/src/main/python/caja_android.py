import hmac
import os
from pathlib import Path
from threading import Thread


def start(data_dir, port, token):
    from caja.respaldos import respaldar_sqlite

    datos = Path(data_dir)
    anterior = datos / 'caja.sqlite3'
    respaldo = datos / 'moccacream-respaldo-anterior.sqlite3'
    if anterior.is_file() and not respaldo.is_file():
        respaldar_sqlite(anterior, respaldo)
    if respaldo.is_file():
        os.environ['HELADERIA_RESPALDO_ANTERIOR'] = str(respaldo)

    os.environ['DJANGO_SETTINGS_MODULE'] = 'caja.settings'
    os.environ['HELADERIA_DB'] = str(datos / 'moccacream.sqlite3')
    os.environ['HELADERIA_HOSTS'] = '127.0.0.1'
    os.environ['HELADERIA_SECRET_KEY'] = hmac.digest(bytes.fromhex(token), b'django', 'sha256').hex()

    import django
    from django.conf import settings
    from django.contrib.staticfiles.handlers import StaticFilesHandler
    from django.core.handlers.wsgi import WSGIHandler
    from django.core.management import call_command
    from django.core.servers.basehttp import ThreadedWSGIServer, WSGIRequestHandler
    from django.db import connections
    from django.http import parse_cookie

    settings.DEBUG = False
    django.setup()
    call_command('migrate', interactive=False, verbosity=0)
    connections.close_all()
    app = StaticFilesHandler(WSGIHandler())

    def local_app(environ, start_response):
        cookie = parse_cookie(environ.get('HTTP_COOKIE', '')).get('moccacream_app', '')
        if not cookie.isascii() or not hmac.compare_digest(cookie, token):
            start_response('403 Forbidden', [('Content-Type', 'text/plain; charset=utf-8')])
            return [b'Acceso restringido']
        return app(environ, start_response)

    server = ThreadedWSGIServer(('127.0.0.1', port), WSGIRequestHandler, ipv6=False)
    server.set_app(local_app)
    Thread(target=server.serve_forever, name='MoccaCream', daemon=True).start()
