from decimal import Decimal

from django import forms
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from .models import Insumo, MovimientoInventario, StockLocal, TipoMovimiento, UnidadMedida
from .operaciones import ErrorOperacion, contexto
from .peticiones import datos_json, error, error_permiso
from .permisos import Autorizacion, AutorizacionInvalida, SinPermiso, auditar, requiere, resolver_autorizante


MAX_EXISTENCIA = 100_000_000
UNIDAD_ENTERA = 'u'


def fraccion_invalida(unidad, *cantidades):
    """Los insumos que se cuentan en unidades (vasos, tapas, porciones) no admiten decimales."""
    return unidad == UNIDAD_ENTERA and any(c is not None and c != c.to_integral_value() for c in cantidades)


def mensaje_unidades(nombre):
    return f'{nombre} se cuenta en unidades: escribe números enteros, sin decimales.'


class FormularioInsumo(forms.Form):
    nombre = forms.CharField(max_length=80)
    unidad = forms.ModelChoiceField(queryset=UnidadMedida.objects.all(), to_field_name='abreviatura')
    existencia = forms.DecimalField(min_value=0, max_value=MAX_EXISTENCIA, max_digits=12, decimal_places=3)
    minimo = forms.DecimalField(min_value=0, max_value=MAX_EXISTENCIA, max_digits=12, decimal_places=3)


class FormularioMovimiento(forms.Form):
    operacion = forms.ChoiceField(choices=[
        (TipoMovimiento.ENTRADA, 'Reposición'), (TipoMovimiento.AJUSTE, 'Ajuste por conteo'),
        (TipoMovimiento.MERMA, 'Merma'), ('umbral', 'Solo mínimo'),
    ])
    cantidad = forms.DecimalField(min_value=0, max_value=MAX_EXISTENCIA, max_digits=12, decimal_places=3, required=False)
    minimo = forms.DecimalField(min_value=0, max_value=MAX_EXISTENCIA, max_digits=12, decimal_places=3)
    # La cantidad viene en presentaciones (galones, fundas, tortas) y se convierte a la unidad base del insumo.
    en_presentaciones = forms.BooleanField(required=False)

    def clean(self):
        datos = super().clean()
        operacion = datos.get('operacion')
        cantidad = datos.get('cantidad')
        if operacion in (TipoMovimiento.ENTRADA, TipoMovimiento.MERMA) and not cantidad:
            self.add_error('cantidad', 'Ingresa una cantidad mayor a cero.')
        if operacion == TipoMovimiento.AJUSTE and cantidad is None:
            self.add_error('cantidad', 'Ingresa la cantidad contada.')
        return datos


def datos_insumo(insumo, saldo=0):
    return {'id': insumo.pk, 'nombre': insumo.nombre, 'unidad': insumo.unidad, 'tipo': insumo.tipo,
            'presentacion': insumo.presentacion, 'contenido': float(insumo.contenido_presentacion),
            'existencia': float(saldo), 'minimo': float(insumo.minimo),
            'url': reverse('actualizar_insumo', args=[insumo.pk])}


def saldos_local(local, insumos=None):
    stocks = StockLocal.objects.filter(local=local)
    if insumos is not None:
        stocks = stocks.filter(insumo_id__in=insumos)
    return dict(stocks.values_list('insumo_id', 'cantidad'))


def existencias(ctx):
    saldos = saldos_local(ctx.local)
    return [datos_insumo(insumo, saldos.get(insumo.pk, 0)) for insumo in
            Insumo.objects.filter(empresa=ctx.empresa, activo=True).order_by('nombre')]


def movimientos_recientes(ctx):
    return [
        {'insumo': mov.insumo.nombre, 'unidad': mov.insumo.unidad, 'tipo': mov.get_tipo_display(),
         'cantidad': float(mov.cantidad), 'saldo': float(mov.saldo),
         'fecha': timezone.localtime(mov.fecha).isoformat(),
         'venta': f'{mov.venta_id:06d}' if mov.venta_id else None,
         'compra': mov.detalle_compra.compra.numero_factura if mov.detalle_compra_id else None}
        for mov in MovimientoInventario.objects.filter(local=ctx.local).select_related('insumo', 'detalle_compra__compra').order_by('-id')[:30]
    ]


def mover_stock(ctx, insumo, diferencia, tipo, **referencias):
    stock, _ = StockLocal.objects.get_or_create(insumo=insumo, local=ctx.local)
    saldo = stock.cantidad + diferencia
    if saldo < 0 or saldo > MAX_EXISTENCIA:
        raise ErrorOperacion(f'Cantidad fuera del saldo permitido para {insumo.nombre}.')
    stock.cantidad = saldo
    stock.save(update_fields=['cantidad'])
    if ctx.local.pk == 1:
        Insumo.objects.filter(pk=insumo.pk).update(existencia=saldo)
    if diferencia:
        costo = referencias.pop('costo_unitario', insumo.costo_unitario)
        MovimientoInventario.objects.create(insumo=insumo, local=ctx.local, operador=ctx.operador,
                                            tipo=tipo, cantidad=diferencia, saldo=saldo,
                                            costo_unitario=costo, **referencias)
    return saldo


@never_cache
@require_http_methods(['GET', 'POST'])
@requiere('inventario.ver')
def inventario(request):
    ctx = contexto(request)
    if request.method == 'GET':
        return JsonResponse({'insumos': existencias(ctx), 'movimientos': movimientos_recientes(ctx)})
    if not ctx.puede('inventario.mover'):
        return error('Tu rol no permite modificar el inventario.', status=403)
    return crear_insumo(request, ctx)


@transaction.atomic
def crear_insumo(request, ctx):
    try:
        formulario = FormularioInsumo(datos_json(request))
    except ValueError:
        return error('Revisa los datos del insumo.')
    if not formulario.is_valid():
        return error('Completa los datos del insumo con cantidades válidas.')
    datos = formulario.cleaned_data
    if Insumo.objects.filter(empresa=ctx.empresa, nombre__iexact=datos['nombre']).exists():
        return error('Ya existe un insumo con ese nombre.')
    medida = datos['unidad']
    if fraccion_invalida(medida.abreviatura, datos['existencia'], datos['minimo']):
        return error(mensaje_unidades(datos['nombre']))
    insumo = Insumo.objects.create(empresa=ctx.empresa, nombre=datos['nombre'], medida=medida,
                                   unidad=medida.abreviatura, minimo=datos['minimo'])
    saldo = mover_stock(ctx, insumo, datos['existencia'], TipoMovimiento.APERTURA)
    auditar('inventario.crear', f'Insumo {insumo.nombre} creado con {saldo} {insumo.unidad}.', ctx, insumo=insumo.pk, saldo=str(saldo))
    return JsonResponse(datos_insumo(insumo, saldo))


@require_POST
@requiere('inventario.mover', 'inventario.ajuste')
def actualizar_insumo(request, pk):
    ctx = contexto(request)
    insumo = get_object_or_404(Insumo, pk=pk, empresa=ctx.empresa, activo=True)
    try:
        entrada = datos_json(request)
        formulario = FormularioMovimiento(entrada)
    except ValueError:
        return error('Revisa los datos del movimiento.')
    try:
        autorizante = resolver_autorizante(ctx, entrada)
        return registrar_movimiento(ctx, insumo, formulario, autorizante)
    except (SinPermiso, AutorizacionInvalida) as exc:
        return error_permiso(exc)


@transaction.atomic
def registrar_movimiento(ctx, insumo, formulario, autorizante):
    pk = insumo.pk
    if not formulario.is_valid():
        return error('Ingresa cantidades válidas para el movimiento y el mínimo.')
    datos = formulario.cleaned_data
    operacion = datos['operacion']
    if datos['en_presentaciones'] and datos['cantidad'] is not None:
        if not insumo.presentacion or insumo.contenido_presentacion <= 0:
            return error(f'{insumo.nombre} no tiene una presentación de compra configurada.')
        datos['cantidad'] = (datos['cantidad'] * insumo.contenido_presentacion).quantize(Decimal('0.001'))
    if fraccion_invalida(insumo.unidad, datos['cantidad'], datos['minimo']):
        return error(mensaje_unidades(insumo.nombre))
    anterior = saldos_local(ctx.local, [pk]).get(pk, 0)
    diferencias = {TipoMovimiento.ENTRADA: lambda: datos['cantidad'], TipoMovimiento.MERMA: lambda: -datos['cantidad'],
                   TipoMovimiento.AJUSTE: lambda: datos['cantidad'] - anterior}
    diferencia = diferencias[operacion]() if operacion in diferencias else 0
    if not 0 <= anterior + diferencia <= MAX_EXISTENCIA:
        return error('El movimiento supera la existencia disponible o el máximo permitido.')
    permiso = 'inventario.ajuste' if operacion in (TipoMovimiento.AJUSTE, TipoMovimiento.MERMA) else 'inventario.mover'
    responsable = Autorizacion(ctx, autorizante).exigir(
        permiso, motivo='Las mermas y los ajustes por conteo requieren la autorización de Administración.'
        if permiso == 'inventario.ajuste' else None)
    minimo_anterior = insumo.minimo
    insumo.minimo = datos['minimo']
    insumo.save(update_fields=['minimo'])
    saldo = mover_stock(ctx, insumo, diferencia, operacion)
    etiqueta = dict(FormularioMovimiento.base_fields['operacion'].choices)[operacion]
    auditar(f'inventario.{operacion}', f'{etiqueta} de {insumo.nombre}: {diferencia:+} {insumo.unidad}, saldo {saldo}.', ctx,
            autorizado_por=responsable, insumo=insumo.pk, diferencia=str(diferencia), saldo=str(saldo),
            minimo_anterior=str(minimo_anterior), minimo=str(insumo.minimo))
    return JsonResponse(datos_insumo(insumo, saldo))
