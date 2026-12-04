from getpass import getpass

from django import forms
from django.contrib.auth.hashers import make_password
from django.core.management import BaseCommand, CommandError
from django.db.models import F

from caja.acceso import validar_clave
from caja.models import Operador
from caja.permisos import auditar


class Command(BaseCommand):
    help = 'Asigna una clave temporal a un operador y lo desbloquea. Sirve para recuperar el acceso de Administración.'

    def add_arguments(self, parser):
        parser.add_argument('usuario', help='Usuario del operador, por ejemplo admin.')

    def handle(self, *args, usuario, **options):
        operador = Operador.objects.filter(usuario=usuario).first()
        if operador is None:
            raise CommandError(f'No existe el operador «{usuario}».')
        clave = getpass('Clave temporal: ')
        if clave != getpass('Repite la clave: '):
            raise CommandError('Las claves no coinciden.')
        try:
            validar_clave(clave, operador.usuario)
        except forms.ValidationError as exc:
            raise CommandError(exc.messages[0]) from None
        Operador.objects.filter(pk=operador.pk).update(
            clave_hash=make_password(clave), debe_cambiar_clave=True, intentos_fallidos=0, bloqueado_hasta=None,
            activo=True, version_sesion=F('version_sesion') + 1)
        auditar('operador.recuperacion', f'Clave de {operador.usuario} restablecida desde la consola del servidor.', operador=operador)
        self.stdout.write(self.style.SUCCESS(f'{operador.nombre} deberá cambiar la clave al ingresar.'))
