from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from urllib.parse import urlencode

from django.db import transaction
from django.db.models import Count, Sum
from django.db.models.functions import TruncDate
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .caja_diaria import ACCIONES_CAJA, leer_fecha, operar_caja, resumen_jornada, turnos_jornada
from .models import CierreDiario, ComprobanteElectronico, MovimientoCaja, Pago, Venta
from .operaciones import ErrorOperacion, contexto, redondear, saldo_caja, sesion_abierta
from .permisos import AutorizacionInvalida, RequiereAutorizacion, SinPermiso, denegar, requiere, resolver_autorizante


PERIODOS = [('diario', 'Día'), ('semanal', 'Semana'), ('mensual', 'Mes'), ('anual', 'Año')]
MENSAJES = {
    'abrir': 'Turno abierto.',
    'cerrar': 'Turno cerrado. Ya puedes abrir otro turno o consolidar la jornada.',
    'movimiento': 'Movimiento de caja registrado.',
    'cerrar_dia': 'Cierre diario registrado. Puedes consultar el efectivo contado y la diferencia.',
}


def url_finanzas(vista='caja', **parametros):
    return f'{reverse("finanzas")}?{urlencode({"vista": vista, **parametros})}'


def limites_periodo(periodo, fecha):
    dia = timedelta(days=1)
    if periodo == 'diario':
        return fecha, fecha + dia
    if periodo == 'semanal':
        inicio = fecha - timedelta(days=fecha.weekday())
        return inicio, inicio + 7 * dia
    if periodo == 'anual':
        return fecha.replace(month=1, day=1), date(fecha.year + 1, 1, 1)
    inicio = fecha.replace(day=1)
    return inicio, (inicio + 32 * dia).replace(day=1)


def fecha_corta(periodo, dia):
    if periodo == 'anual':
        return date_format(dia, 'M').rstrip('.')
    return date_format(dia, 'D j') if periodo == 'semanal' else str(dia.day)


@transaction.atomic
def registro_periodo(ctx, periodo, inicio, fin):
    zona = timezone.get_current_timezone()
    ventas = Venta.objects.filter(
        empresa=ctx.empresa, punto__local=ctx.local, estado__in=(Venta.Estado.EMITIDA, Venta.Estado.ANULADA),
        fecha__gte=datetime.combine(inicio, time.min, tzinfo=zona), fecha__lt=datetime.combine(fin, time.min, tzinfo=zona),
    )
    notas = ComprobanteElectronico.objects.filter(
        venta__empresa=ctx.empresa, punto__local=ctx.local, fecha_emision__gte=inicio, fecha_emision__lt=fin,
        tipo=ComprobanteElectronico.Tipo.NOTA, estado_sri__in=(ComprobanteElectronico.INTERNO, 'autorizado'),
        venta__estado=Venta.Estado.ANULADA,
    )
    diarios = ventas.annotate(dia=TruncDate('fecha', tzinfo=zona)).values('dia').annotate(
        ventas=Count('pk'), cobrado=Sum('total_centavos'), iva=Sum('iva'), descuento=Sum('descuento'), propina=Sum('propina'),
    ).order_by('dia')
    devoluciones = notas.values('fecha_emision').annotate(total=Sum('valor_total'), cantidad=Count('pk')).order_by('fecha_emision')

    campos = ('ventas', 'cobrado', 'iva', 'descuento', 'propina', 'devuelto', 'notas')
    totales = dict.fromkeys(campos, 0)
    categorias = defaultdict(lambda: dict.fromkeys(campos, 0))
    for fila in diarios:
        clave = fila['dia'].replace(day=1) if periodo == 'anual' else fila['dia']
        for campo in ('ventas', 'cobrado', 'iva', 'descuento', 'propina'):
            categorias[clave][campo] += fila[campo]
            totales[campo] += fila[campo]
    for fila in devoluciones:
        dia = fila['fecha_emision']
        clave = dia.replace(day=1) if periodo == 'anual' else dia
        categorias[clave]['devuelto'] += fila['total']
        categorias[clave]['notas'] += fila['cantidad']
        totales['devuelto'] += fila['total']
        totales['notas'] += fila['cantidad']

    fechas = ([inicio.replace(month=mes) for mes in range(1, 13)] if periodo == 'anual' else
              [inicio + timedelta(days=offset) for offset in range((fin - inicio).days)])
    filas = [categorias[dia] | {'dia': dia, 'neto': categorias[dia]['cobrado'] - categorias[dia]['devuelto'],
                               'etiqueta': fecha_corta(periodo, dia)} for dia in fechas]
    escala = max(max(abs(fila['neto']) for fila in filas), 1)
    for i, fila in enumerate(filas):
        fila['altura'] = round(100 * abs(fila['neto']) / escala)
        fila['etiqueta_visible'] = periodo != 'mensual' or i % 5 == 0 or i == len(filas) - 1

    medios = {}
    agrupados = Pago.objects.filter(venta__in=ventas).values('forma_id', 'forma__nombre').annotate(total=Sum('valor'))
    reintegros = Pago.objects.filter(venta_id__in=notas.values('venta_id')).values('forma_id', 'forma__nombre').annotate(total=Sum('valor'))
    for grupo, nombre_campo in ((agrupados, 'cobrado'), (reintegros, 'devuelto')):
        for fila in grupo:
            metodo = medios.setdefault(fila['forma_id'], {'nombre': fila['forma__nombre'], 'cobrado': 0, 'devuelto': 0})
            metodo[nombre_campo] += fila['total']
    faltantes = {campo: totales[campo] - sum(pago[campo] for pago in medios.values()) for campo in ('cobrado', 'devuelto')}
    if any(faltantes.values()):
        medios[0] = {'nombre': 'Sin detalle de pago', **faltantes}
    desglose = [pago | {'neto': pago['cobrado'] - pago['devuelto']} for pago in medios.values()]
    desglose.sort(key=lambda pago: (-pago['cobrado'], pago['nombre']))

    return {'totales': totales, 'filas': filas, 'pagos': desglose, 'neto': totales['cobrado'] - totales['devuelto'],
            'ticket': redondear(Decimal(totales['cobrado']) / totales['ventas']) if totales['ventas'] else 0,
            'hay_grafico': periodo != 'diario' and any(fila['neto'] for fila in filas),
            'hay_negativos': any(fila['neto'] < 0 for fila in filas)}


def panel_reportes(ctx, fecha, periodo, hoy):
    inicio, fin = limites_periodo(periodo, fecha)
    anterior = inicio - timedelta(days=1)
    usa_actual = inicio <= hoy < fin
    return {'periodo': periodo, 'periodos': [(codigo, nombre, url_finanzas('reportes', periodo=codigo, fecha=fecha))
                                            for codigo, nombre in PERIODOS],
            'nombre_periodo': dict(PERIODOS)[periodo], 'inicio': inicio, 'ultimo': fin - timedelta(days=1),
            'anterior': url_finanzas('reportes', periodo=periodo, fecha=anterior) if anterior.year >= 1900 else None,
            'siguiente': url_finanzas('reportes', periodo=periodo, fecha=fin) if fin.year <= 9998 else None,
            'actual': None if usa_actual else url_finanzas('reportes', periodo=periodo, fecha=hoy),
            **registro_periodo(ctx, periodo, inicio, fin)}


@transaction.atomic
def panel_caja(ctx, fecha, hoy, abierta):
    turnos = turnos_jornada(ctx.punto, fecha)
    cierre = CierreDiario.objects.filter(punto=ctx.punto, fecha=fecha).select_related('operador').first()
    turno = abierta if abierta and abierta.fecha_operativa == fecha else None
    recientes = list(CierreDiario.objects.filter(punto=ctx.punto).select_related('operador').order_by('-fecha')[:10])
    return {'turno': turno, 'otra_fecha': abierta.fecha_operativa if abierta and not turno else None,
            'turno_anterior': bool(turno and fecha != hoy), 'puede_abrir': fecha == hoy and not abierta and not cierre,
            'saldo_turno': saldo_caja(turno) if turno else 0, 'cierre': cierre, 'cierres_recientes': recientes,
            'balance': cierre.balance if cierre else resumen_jornada(turnos),
            'turnos': list(turnos.select_related('operador').order_by('fecha_apertura')),
            'movimientos': list(MovimientoCaja.objects.filter(sesion__in=turnos).select_related('operador').order_by('-pk')[:40])}


@never_cache
@require_http_methods(['GET', 'POST'])
@requiere('caja.turno', 'reportes.ver')
def finanzas(request):
    ctx = contexto(request)
    vista = 'reportes' if request.GET.get('vista') == 'reportes' and request.method == 'GET' else 'caja'
    if vista == 'caja' and not ctx.puede('caja.turno'):
        vista = 'reportes'
    if vista == 'reportes' and not ctx.puede('reportes.ver'):
        return denegar(request, 'Los reportes de ventas están disponibles para Supervisión y Administración.', 'reportes.ver')
    hoy = timezone.localdate()
    requiere_autorizacion = ''
    abierta = sesion_abierta(ctx.punto) if vista == 'caja' else None
    defecto = abierta.fecha_operativa if abierta and abierta.fecha_operativa < hoy else hoy
    fecha = defecto
    mensaje_error = ''
    texto_fecha = request.POST.get('fecha_operativa') if request.method == 'POST' else request.GET.get('fecha')
    if texto_fecha:
        try:
            fecha = leer_fecha(texto_fecha)
        except ErrorOperacion as exc:
            mensaje_error = str(exc)
    if vista == 'caja' and fecha > hoy:
        fecha = hoy
        mensaje_error = 'Selecciona hoy o una jornada anterior.'
    if request.method == 'POST' and not mensaje_error:
        accion = request.POST.get('accion')
        if accion in ACCIONES_CAJA:
            try:
                autorizante = resolver_autorizante(ctx, request.POST)
                fecha_operada = operar_caja(ctx, request.POST, accion, autorizante)
                return redirect(url_finanzas(fecha=fecha_operada, listo=accion))
            except (ErrorOperacion, SinPermiso, AutorizacionInvalida) as exc:
                mensaje_error = str(exc)
                requiere_autorizacion = accion if isinstance(exc, (RequiereAutorizacion, AutorizacionInvalida)) else ''
        else:
            mensaje_error = 'Elige una operación de caja válida.'
    periodo = request.GET.get('periodo', 'semanal')
    if periodo not in dict(PERIODOS):
        periodo = 'semanal'
    datos = panel_reportes(ctx, fecha, periodo, hoy) if vista == 'reportes' else panel_caja(ctx, fecha, hoy, abierta)
    return render(request, 'finanzas.html', {'ctx': ctx, 'vista': vista, 'hoy': hoy, 'fecha': fecha, 'error': mensaje_error,
                                            'requiere_autorizacion': requiere_autorizacion,
                                            'mensaje': MENSAJES.get(request.GET.get('listo'), ''), **datos})
