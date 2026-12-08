import os
from getpass import getpass

from django.core.management.base import BaseCommand, CommandError
from django.utils.timezone import localtime


class Command(BaseCommand):
    help = 'Verifica un certificado PKCS#12 y hace una prueba local de firma XML para el SRI.'

    def add_arguments(self, parser):
        parser.add_argument('--certificado', default=os.environ.get('HELADERIA_FIRMA_P12'),
                            help='Ruta al certificado PKCS#12. También se puede indicar con HELADERIA_FIRMA_P12.')

    def handle(self, *args, certificado, **options):
        if not certificado:
            raise CommandError('Indica --certificado o configura HELADERIA_FIRMA_P12.')
        try:
            from caja.firma_sri import ErrorFirma, cargar_certificado, probar_firma
        except ImportError as exc:
            raise CommandError('Instala las dependencias de requirements-firma-sri.txt.') from exc
        clave = os.environ.get('HELADERIA_FIRMA_CLAVE') or getpass('Clave del certificado: ')
        try:
            privada, cert = cargar_certificado(certificado, clave)
            probar_firma(privada, cert)
        except ErrorFirma as exc:
            raise CommandError(str(exc)) from None
        self.stdout.write(self.style.SUCCESS(
            f'Prueba local XAdES-BES válida. Certificado vigente hasta {localtime(cert.not_valid_after_utc):%d/%m/%Y %H:%M %Z}.'
        ))
