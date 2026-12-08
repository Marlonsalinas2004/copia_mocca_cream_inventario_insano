from datetime import date

from django import forms
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from .models import CierreDiario, MovimientoCaja, SesionCaja
from .operaciones import ErrorOperacion, dinero, redondear, saldo_caja, sesion_abierta
from .permisos import Autorizacion, auditar


TIPOS_BALANCE = ('venta', 'ingreso', 'retiro', 'gasto', 'devolucion')
CAMPO_MONTO = forms.DecimalField(min_value=0, max_value=1000000, decimal_places=2)
ACCIONES_CAJA = ('abrir', 'cerrar', 'movimiento', 'cerrar_dia')


def leer_fecha(texto):
    try:
        fecha = date.fromisoformat(texto)
    except (TypeError, ValueError):
        raise ErrorOperacion('Selecciona una fecha válida.') from None
    if not 1900 <= fecha.year <= 9998:
        raise ErrorOperacion('Selecciona una fecha entre 1900 y 9998.')
    return fecha


def monto_centavos(texto):
    try:
        return redondear(CAMPO_MONTO.clean(texto) * 100)
    except forms.ValidationError:
        raise ErrorOperacion('Ingresa un monto válido en USD con hasta dos decimales.') from None


def turnos_jornada(punto, fecha):
    return SesionCaja.objects.filter(punto=punto, fecha_operativa=fecha)


def resumen_jornada(turnos):
    totales = turnos.aggregate(fondo=Sum('monto_inicial', default=0), contado=Sum('monto_contado', default=0),
                              diferencia=Sum('diferencia', default=0))
    movimientos = MovimientoCaja.objects.filter(sesion__in=turnos).values('tipo').annotate(total=Sum('monto'))
    por_tipo = {fila['tipo']: fila['total'] for fila in movimientos}
    return totales | {tipo: por_tipo.get(tipo, 0) for tipo in TIPOS_BALANCE} | {
        'turnos': turnos.count(), 'esperado': totales['fondo'] + sum(por_tipo.values()),
    }


def cerrar_turno(ctx, autorizacion, sesion, monto):
    esperado = saldo_caja(sesion)
    responsable = ctx.operador
    if monto != esperado:
        responsable = autorizacion.exigir('caja.diferencia', motivo=(
            f'El conteo difiere en {dinero(monto - esperado)} USD del efectivo esperado. '
            'Cerrar con diferencia requiere la autorización de Administración.'))
    sesion.fecha_cierre = timezone.now()
    sesion.monto_esperado = esperado
    sesion.monto_contado = monto
    sesion.diferencia = monto - esperado
    sesion.save(update_fields=['fecha_cierre', 'monto_esperado', 'monto_contado', 'diferencia'])
    auditar('caja.cerrar', f'Turno #{sesion.pk} cerrado: esperado {dinero(esperado)}, contado {dinero(monto)} USD.', ctx,
            autorizado_por=responsable, sesion=sesion.pk, esperado=esperado, contado=monto, diferencia=sesion.diferencia)


def validar_turno(sesion, recibido):
    if recibido and str(sesion.pk) != recibido:
        raise ErrorOperacion('El turno cambió. Revisa sus datos antes de continuar.')


def finalizar_jornada(ctx, autorizacion, datos, sesion, hoy):
    fecha = leer_fecha(datos.get('fecha_operativa'))
    if fecha > hoy:
        raise ErrorOperacion('Solo puedes consolidar jornadas que ya comenzaron.')
    if CierreDiario.objects.filter(punto=ctx.punto, fecha=fecha).exists():
        return fecha
    turnos = turnos_jornada(ctx.punto, fecha)
    if not turnos.exists():
        raise ErrorOperacion('Esta jornada no tiene turnos registrados.')
    responsable = autorizacion.exigir('caja.cierre_dia', motivo='El cierre diario requiere la autorización de Administración.')
    if sesion and sesion.fecha_operativa == fecha:
        validar_turno(sesion, datos.get('sesion'))
        cerrar_turno(ctx, autorizacion, sesion, monto_centavos(datos.get('monto')))
    elif datos.get('sesion'):
        raise ErrorOperacion('El turno cambió. Revisa sus datos antes de cerrar la jornada.')
    balance = resumen_jornada(turnos)
    CierreDiario.objects.create(punto=ctx.punto, fecha=fecha, operador=ctx.operador, balance=balance)
    auditar('caja.cierre_dia', f'Cierre diario del {fecha:%d/%m/%Y}: contado {dinero(balance["contado"])}, '
            f'diferencia {dinero(balance["diferencia"])} USD.', ctx, autorizado_por=responsable, fecha=fecha.isoformat(),
            diferencia=balance['diferencia'])
    return fecha


@transaction.atomic
def operar_caja(ctx, datos, accion, autorizante=None):
    autorizacion = Autorizacion(ctx, autorizante)
    autorizacion.exigir('caja.turno')
    hoy = timezone.localdate()
    sesion = sesion_abierta(ctx.punto)
    if accion == 'cerrar_dia':
        return finalizar_jornada(ctx, autorizacion, datos, sesion, hoy)
    if accion not in ACCIONES_CAJA:
        raise ErrorOperacion('Elige una operación de caja válida.')
    monto = monto_centavos(datos.get('monto'))
    if accion == 'abrir':
        if sesion:
            raise ErrorOperacion('Cierra el turno abierto antes de iniciar otro.')
        if CierreDiario.objects.filter(punto=ctx.punto, fecha=hoy).exists():
            raise ErrorOperacion('El día ya tiene un cierre diario. Podrás abrir caja en la próxima jornada.')
        nueva = SesionCaja.objects.create(punto=ctx.punto, operador=ctx.operador, monto_inicial=monto, fecha_operativa=hoy)
        auditar('caja.abrir', f'Turno #{nueva.pk} abierto con {dinero(monto)} USD.', ctx, sesion=nueva.pk, fondo=monto)
        return hoy
    if not sesion:
        raise ErrorOperacion('Abre un turno de caja para registrar esta operación.')
    validar_turno(sesion, datos.get('sesion'))
    fecha = sesion.fecha_operativa
    if accion == 'cerrar':
        cerrar_turno(ctx, autorizacion, sesion, monto)
        return fecha
    if fecha != hoy:
        raise ErrorOperacion('Cierra el turno anterior antes de registrar movimientos de hoy.')
    tipo = datos.get('tipo')
    motivo = (datos.get('motivo') or '').strip()
    if tipo not in ('ingreso', 'retiro', 'gasto') or not 1 <= len(motivo) <= 200 or not monto:
        raise ErrorOperacion('Ingresa un monto positivo y un motivo para el movimiento.')
    responsable = ctx.operador
    if tipo != 'ingreso':
        responsable = autorizacion.exigir('caja.salida', motivo='Los retiros y gastos de efectivo requieren la autorización de Administración.')
        monto = -monto
    if saldo_caja(sesion) + monto < 0:
        raise ErrorOperacion('El efectivo del turno no cubre la salida.')
    MovimientoCaja.objects.create(sesion=sesion, operador=ctx.operador, monto=monto, tipo=tipo, motivo=motivo)
    auditar(f'caja.{tipo}', f'{tipo.capitalize()} de {dinero(abs(monto))} USD en el turno #{sesion.pk}: {motivo}', ctx,
            autorizado_por=responsable, sesion=sesion.pk, monto=monto)
    return fecha
