"""Utilidades compartidas por las pruebas: crear operadores con clave e iniciar sesión."""
from django.contrib.auth.hashers import make_password

from .models import Operador, PuntoEmision

CLAVE = 'clave-de-prueba-9'
PIN = '4826'


def preparar_operador(usuario, rol=None, **extra):
    """Asigna clave y PIN al operador (lo crea si no existe) en el punto 1."""
    punto = PuntoEmision.objects.select_related('local__empresa').get(pk=1)
    operador = Operador.objects.filter(usuario=usuario).first() or Operador(
        usuario=usuario, nombre=usuario.capitalize(), empresa=punto.local.empresa, local=punto.local)
    if rol:
        operador.rol = rol
    operador.clave_hash = make_password(CLAVE)
    operador.pin_hash = make_password(PIN)
    operador.debe_cambiar_clave = False
    operador.activo = True
    for campo, valor in extra.items():
        setattr(operador, campo, valor)
    operador.save()
    return operador


def ingresar(client, usuario, rol=None, punto=1, **extra):
    if not Operador.objects.filter(rol=Operador.Rol.ADMIN, activo=True).exclude(clave_hash='').exists():
        preparar_operador('demo')  # Sin un administrador con clave, el ingreso muestra la configuración inicial.
    operador = preparar_operador(usuario, rol, **extra)
    respuesta = client.post('/ingresar/', {'punto': punto, 'usuario': usuario, 'clave': CLAVE})
    assert respuesta.status_code == 302, respuesta.content[:500]
    return operador
