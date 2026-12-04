"""Utilidades compartidas por las pruebas: crear operadores con clave e iniciar sesión."""
from django.contrib.auth.hashers import make_password

from .models import Categoria, Insumo, Operador, Producto, PuntoEmision, RecetaVariante, SesionCaja, StockLocal, Variante

CLAVE = 'clave-de-prueba-9'
PIN = '4826'
ROLES = {'admin': Operador.Rol.ADMIN, 'supervisor': Operador.Rol.SUPERVISOR, 'bodega': Operador.Rol.BODEGA}


def preparar_operador(usuario, rol=None, **extra):
    """Asigna clave y PIN al operador (lo crea si no existe) en el punto 1."""
    punto = PuntoEmision.objects.select_related('local__empresa').get(pk=1)
    operador = Operador.objects.filter(usuario=usuario).first() or Operador(
        usuario=usuario, nombre=usuario.capitalize(), empresa=punto.local.empresa, local=punto.local)
    operador.rol = rol or ROLES.get(usuario, operador.rol)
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
        preparar_operador('admin')  # Sin un administrador con clave, el ingreso muestra la configuración inicial.
    operador = preparar_operador(usuario, rol, **extra)
    respuesta = client.post('/ingresar/', {'punto': punto, 'usuario': usuario, 'clave': CLAVE})
    assert respuesta.status_code == 302, respuesta.content[:500]
    return operador


def preparar_caja_prueba():
    punto = PuntoEmision.objects.select_related('local').get(pk=1)
    empresa = punto.local.empresa
    admin = Operador.objects.get(usuario='admin')
    SesionCaja.objects.create(punto=punto, operador=admin, monto_inicial=0)
    familia = Categoria.objects.create(empresa=empresa, nombre='Pruebas')
    producto = Producto.objects.create(pk=1, empresa=empresa, familia=familia, categoria=familia.nombre,
                                       nombre='Producto de prueba', precio_centavos=150)
    variante = Variante.objects.create(producto=producto, nombre='Porción', precio_centavos=150, principal=True)
    insumo = Insumo.objects.create(empresa=empresa, nombre='Insumo de prueba', unidad='u')
    StockLocal.objects.create(insumo=insumo, local=punto.local, cantidad=100)
    RecetaVariante.objects.create(variante=variante, insumo=insumo, cantidad=1)
    return producto, insumo
