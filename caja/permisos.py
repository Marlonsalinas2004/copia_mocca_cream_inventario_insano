"""Permisos por rol, autorizaciones de supervisor, alcance de los datos y bitácora de auditoría.

Las vistas preguntan por permisos («¿puede anular comprobantes?») y nunca por roles.
Para crear o ajustar un rol basta con editar PERMISOS_POR_ROL.
"""
from datetime import timedelta
from functools import wraps

from django.contrib.auth.hashers import check_password
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone

from .models import ComprobanteElectronico, Operador, RegistroAuditoria, Venta


# Catálogo de permisos. La descripción se muestra en la ayuda y en los mensajes.
PERMISOS = {
    'venta.cobrar': 'Cobrar ventas',
    'venta.borrador': 'Guardar pedidos como borrador',
    'venta.descuento_alto': 'Aplicar descuentos mayores al límite configurado',
    'ventas.ver_punto': 'Ver el historial y los comprobantes del propio punto de emisión',
    'ventas.ver_local': 'Ver el historial y los comprobantes de todo el local',
    'caja.turno': 'Abrir y cerrar turnos de caja y registrar ingresos de efectivo',
    'caja.salida': 'Registrar retiros y gastos de efectivo',
    'caja.diferencia': 'Cerrar un turno con diferencia de caja',
    'caja.cierre_dia': 'Registrar el cierre diario',
    'reportes.ver': 'Ver los reportes de ventas del local',
    'pedidos.preparar': 'Gestionar borradores y la preparación de pedidos',
    'comprobantes.ver': 'Consultar comprobantes electrónicos y su XML',
    'comprobantes.gestionar': 'Reintentar, simular envíos y enviar comprobantes por correo',
    'comprobante.anular': 'Anular facturas con nota de crédito',
    'inventario.ver': 'Consultar existencias y movimientos de inventario',
    'inventario.mover': 'Crear insumos, registrar reposiciones y cambiar mínimos',
    'inventario.ajuste': 'Registrar mermas y ajustes por conteo',
    'compras.registrar': 'Registrar compras y gestionar proveedores',
    'costos.ver': 'Ver costos de compra e importes de facturas de proveedor',
    'productos.editar': 'Crear y editar productos, precios y recetas',
    'ajustes.editar': 'Cambiar los ajustes de la caja',
    'organizacion.gestionar': 'Gestionar empresas, locales, puntos, operadores, clientes y medios de pago',
    'catalogos.gestionar': 'Gestionar categorías, IVA, unidades, insumos, variantes y opciones',
    'auditoria.ver': 'Consultar la bitácora de auditoría',
    'clientes.ver': 'Consultar la ficha y las compras de los clientes',
    'clientes.gestionar': 'Corregir o eliminar los datos personales de los clientes',
}
TODOS = frozenset(PERMISOS)

R = Operador.Rol
PERMISOS_POR_ROL = {
    R.ADMIN: TODOS,
    R.SUPERVISOR: frozenset({
        'venta.cobrar', 'venta.borrador', 'venta.descuento_alto', 'ventas.ver_local',
        'caja.turno', 'caja.salida', 'caja.diferencia', 'caja.cierre_dia', 'reportes.ver',
        'pedidos.preparar', 'comprobantes.ver', 'comprobantes.gestionar', 'comprobante.anular',
        'inventario.ver', 'inventario.mover', 'inventario.ajuste', 'compras.registrar', 'clientes.ver',
    }),
    R.CAJA: frozenset({
        'venta.cobrar', 'venta.borrador', 'ventas.ver_punto', 'caja.turno',
        'pedidos.preparar', 'comprobantes.ver', 'comprobantes.gestionar',
    }),
    R.BODEGA: frozenset({'inventario.ver', 'inventario.mover', 'compras.registrar'}),
}

# Cada sección de Gestión exige un permiso. Las pestañas que el operador no puede usar no se muestran.
SECCIONES_GESTION = [('organizacion', 'Organización', 'organizacion.gestionar'), ('catalogos', 'Catálogos', 'catalogos.gestionar'),
                     ('compras', 'Compras', 'compras.registrar'), ('pedidos', 'Preparación', 'pedidos.preparar'),
                     ('documentos', 'Comprobantes', 'comprobantes.ver'), ('clientes', 'Clientes', 'clientes.ver'),
                     ('auditoria', 'Auditoría', 'auditoria.ver')]

# Acciones sensibles que un operador sin el permiso puede completar si otra persona con ese permiso
# confirma su usuario y su clave o PIN en el momento.
AUTORIZABLES = frozenset({'venta.descuento_alto', 'caja.salida', 'caja.diferencia', 'caja.cierre_dia',
                          'comprobante.anular', 'inventario.ajuste'})

MAX_INTENTOS = 5
TIEMPO_BLOQUEO = timedelta(minutes=5)


def permisos_de(operador):
    return PERMISOS_POR_ROL.get(operador.rol, frozenset()) if operador and operador.activo else frozenset()


def tiene(operador, permiso):
    if permiso not in PERMISOS:
        raise KeyError(f'Permiso desconocido: {permiso}')
    return permiso in permisos_de(operador)


# --- Bitácora -------------------------------------------------------------------------------------

def ip_de(request):
    return request.META.get('REMOTE_ADDR') or None if request is not None else None


def auditar(accion, descripcion, ctx=None, *, operador=None, autorizado_por=None, punto=None, ip=None, **datos):
    """Registra una acción. Dentro de una transacción, el registro se confirma o se deshace con la operación."""
    operador = operador or (ctx.operador if ctx else None)
    punto = punto or (ctx.punto if ctx else None)
    if autorizado_por is not None and operador is not None and autorizado_por.pk == operador.pk:
        autorizado_por = None
    RegistroAuditoria.objects.create(
        accion=accion, descripcion=descripcion[:300], datos=datos, operador=operador, autorizado_por=autorizado_por,
        punto=punto, local=punto.local if punto else None,
        empresa=punto.local.empresa if punto else (operador.empresa if operador else None),
        ip=ip or (ctx.ip if ctx else None),
    )


# --- Credenciales ---------------------------------------------------------------------------------

class CredencialBloqueada(Exception):
    pass


def minutos_restantes(operador):
    return max(1, int((operador.bloqueado_hasta - timezone.now()).total_seconds() // 60) + 1)


def verificar_credencial(operador, secreto, *, punto=None, ip=None, motivo='ingreso'):
    """Comprueba la clave o el PIN. Cuenta los fallos y bloquea temporalmente tras MAX_INTENTOS.

    Debe llamarse fuera de transacciones que puedan deshacerse, para que los fallos queden registrados.
    """
    ahora = timezone.now()
    if operador.bloqueado_hasta and operador.bloqueado_hasta > ahora:
        raise CredencialBloqueada(f'Usuario bloqueado por intentos fallidos. Intenta de nuevo en {minutos_restantes(operador)} min.')
    secreto = secreto or ''
    correcto = bool(secreto) and any(hash_ and check_password(secreto, hash_) for hash_ in (operador.clave_hash, operador.pin_hash))
    if correcto:
        if operador.intentos_fallidos or operador.bloqueado_hasta:
            Operador.objects.filter(pk=operador.pk).update(intentos_fallidos=0, bloqueado_hasta=None)
            operador.intentos_fallidos, operador.bloqueado_hasta = 0, None
        return True
    operador.intentos_fallidos += 1
    campos = {'intentos_fallidos': operador.intentos_fallidos}
    if operador.intentos_fallidos >= MAX_INTENTOS:
        operador.bloqueado_hasta = ahora + TIEMPO_BLOQUEO
        campos = {'intentos_fallidos': 0, 'bloqueado_hasta': operador.bloqueado_hasta}
        operador.intentos_fallidos = 0
        auditar('acceso.bloqueo', f'{operador.usuario} quedó bloqueado {TIEMPO_BLOQUEO.seconds // 60} min por intentos fallidos.',
                operador=operador, punto=punto, ip=ip, motivo=motivo)
    else:
        auditar('acceso.fallido', f'Clave o PIN incorrecto para {operador.usuario} ({motivo}).',
                operador=operador, punto=punto, ip=ip, motivo=motivo)
    Operador.objects.filter(pk=operador.pk).update(**campos)
    if operador.bloqueado_hasta and operador.bloqueado_hasta > ahora:
        raise CredencialBloqueada(f'Usuario bloqueado por intentos fallidos. Intenta de nuevo en {minutos_restantes(operador)} min.')
    return False


# --- Autorización de supervisor -------------------------------------------------------------------

class SinPermiso(Exception):
    def __init__(self, permiso, mensaje=None):
        self.permiso = permiso
        super().__init__(mensaje or f'Tu rol no permite: {PERMISOS[permiso].lower()}.')


class RequiereAutorizacion(SinPermiso):
    """La acción es posible con la autorización de otra persona que tenga el permiso."""


class AutorizacionInvalida(Exception):
    pass


def datos_autorizacion(datos):
    """Lee el usuario y la clave del autorizante desde un JSON ({autorizacion: {...}}) o desde un formulario."""
    anidado = datos.get('autorizacion') if hasattr(datos, 'get') else None
    if isinstance(anidado, dict):
        usuario, clave = anidado.get('usuario'), anidado.get('clave')
    else:
        usuario, clave = datos.get('autoriza_usuario'), datos.get('autoriza_clave')
    usuario = usuario.strip() if isinstance(usuario, str) else ''
    clave = clave if isinstance(clave, str) else ''
    return usuario[:50], clave[:128]


def resolver_autorizante(ctx, datos):
    """Valida las credenciales de quien autoriza. Se llama fuera de la transacción de la operación."""
    usuario, clave = datos_autorizacion(datos)
    if not usuario and not clave:
        return None
    if usuario == ctx.operador.usuario:
        raise AutorizacionInvalida('La autorización debe darla otra persona.')
    operador = Operador.objects.filter(usuario=usuario, activo=True).select_related('empresa').first()
    if operador is None or not operador.tiene_credencial or not operador.puede_trabajar_en(ctx.punto):
        auditar('autorizacion.fallida', f'Autorización rechazada: usuario «{usuario}» no válido en este punto.', ctx)
        raise AutorizacionInvalida('Usuario o clave de autorización incorrectos.')
    try:
        if not verificar_credencial(operador, clave, punto=ctx.punto, ip=ctx.ip, motivo='autorización'):
            raise AutorizacionInvalida('Usuario o clave de autorización incorrectos.')
    except CredencialBloqueada as exc:
        raise AutorizacionInvalida(str(exc)) from None
    return operador


class Autorizacion:
    """Decide quién responde por una acción sensible: el propio operador o un autorizante distinto."""

    def __init__(self, ctx, autorizante=None):
        self.ctx = ctx
        self.autorizante = autorizante

    def exigir(self, permiso, excluir=(), motivo=None):
        excluir = {pk for pk in excluir if pk}
        operador = self.ctx.operador
        if tiene(operador, permiso) and operador.pk not in excluir:
            return operador
        candidato = self.autorizante
        if candidato is not None and tiene(candidato, permiso) and candidato.pk not in excluir and candidato.pk != operador.pk:
            return candidato
        mensaje = motivo or f'Esta acción requiere autorización: {PERMISOS[permiso].lower()}.'
        if permiso in AUTORIZABLES:
            raise RequiereAutorizacion(permiso, mensaje)
        raise SinPermiso(permiso, mensaje)


# --- Decorador de vistas --------------------------------------------------------------------------

def espera_json(request):
    return 'application/json' in request.headers.get('Accept', '') or request.content_type == 'application/json'


def denegar(request, mensaje, permiso=None, status=403):
    ctx = getattr(request, 'ctx', None)
    if ctx is not None and permiso:
        auditar('permiso.denegado', f'{request.method} {request.path[:200]}', ctx, permiso=permiso)
    if espera_json(request):
        return JsonResponse({'error': mensaje}, status=status)
    return render(request, 'restringido.html', {'ctx': ctx, 'mensaje': mensaje,
                                                'inicio': inicio_para(ctx.operador) if ctx else reverse('ingresar')}, status=status)


def requiere(*permisos):
    """Permite la vista si el operador tiene al menos uno de los permisos indicados."""
    for permiso in permisos:
        if permiso not in PERMISOS:
            raise KeyError(f'Permiso desconocido: {permiso}')

    def decorador(vista):
        @wraps(vista)
        def envoltura(request, *args, **kwargs):
            ctx = getattr(request, 'ctx', None)
            if ctx is None:
                return denegar(request, 'Inicia sesión para continuar.', status=401)
            if not any(ctx.puede(permiso) for permiso in permisos):
                return denegar(request, 'Tu rol no tiene acceso a esta área.', permisos[0])
            return vista(request, *args, **kwargs)
        envoltura.permisos_requeridos = permisos
        return envoltura
    return decorador


def inicio_para(operador):
    """Pantalla inicial según lo que el operador puede hacer."""
    if tiene(operador, 'venta.cobrar'):
        return reverse('caja')
    if tiene(operador, 'inventario.ver'):
        return reverse('caja') + '#inventario'
    return reverse('gestion')


# --- Alcance de los datos -------------------------------------------------------------------------

def ventas_visibles(ctx):
    """Ventas que el operador puede consultar: todo el local o solo su punto de emisión."""
    ventas = Venta.objects.filter(empresa=ctx.empresa, punto__local=ctx.local)
    if ctx.puede('ventas.ver_local'):
        return ventas
    if ctx.puede('ventas.ver_punto'):
        return ventas.filter(punto=ctx.punto)
    return ventas.none()


def comprobantes_visibles(ctx):
    documentos = ComprobanteElectronico.objects.filter(venta__empresa=ctx.empresa, punto__local=ctx.local)
    if not ctx.puede('comprobantes.ver'):
        return documentos.none()
    return documentos if ctx.puede('ventas.ver_local') else documentos.filter(punto=ctx.punto)


# --- Plantillas -----------------------------------------------------------------------------------

def contexto_plantillas(request):
    from django.conf import settings
    ctx = getattr(request, 'ctx', None)
    return {'permisos': permisos_de(ctx.operador) if ctx else frozenset(), 'sesion_ctx': ctx,
            'inactividad_minutos': settings.HELADERIA_INACTIVIDAD_MINUTOS}
