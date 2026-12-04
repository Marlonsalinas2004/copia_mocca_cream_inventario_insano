from ipaddress import IPv4Address, IPv4Network

from django.conf import settings
from django.core.management import BaseCommand, CommandError, call_command


REDES_PRIVADAS = tuple(IPv4Network(red) for red in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))


class Command(BaseCommand):
    help = 'Abre la caja para una tablet en la misma red local.'

    def add_arguments(self, parser):
        parser.add_argument('direccion', type=IPv4Address, help='IPv4 privada de la computadora con Django.')
        parser.add_argument('--puerto', type=int, default=8000)

    def handle(self, *args, direccion, puerto, **options):
        if not any(direccion in red for red in REDES_PRIVADAS):
            raise CommandError('Indica una IPv4 privada de la computadora, como 192.168.1.23.')
        if not 1 <= puerto <= 65535:
            raise CommandError('El puerto debe estar entre 1 y 65535.')

        destino = f'{direccion}:{puerto}'
        hosts_originales = settings.ALLOWED_HOSTS
        settings.ALLOWED_HOSTS = [str(direccion)]
        try:
            self.stdout.write(f'En la tablet, abre http://{destino}/ desde la misma red Wi-Fi.')
            call_command('runserver', destino, use_reloader=False)
        finally:
            settings.ALLOWED_HOSTS = hosts_originales
