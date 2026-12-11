import json
import logging
import re
import sqlite3
import time
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

from django import forms
from django.conf import settings
from django.core.paginator import Paginator
from django.db import connection, transaction
from django.db.models import Count, Exists, OuterRef, Prefetch, Sum
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from .fotos import foto_predeterminada, preparar_foto
from .inventario import existencias
from .models import (
    Categoria, Cliente, ComprobanteElectronico, Configuracion, Factura, FormaPago, FotoProducto, GrupoOpciones, Impresion,
    IngredienteProducto, Insumo, MetodoPago, Opcion, Producto, ProductoGrupo, TarifaIVA,
    TipoIdentificacion, TipoProducto, UnidadMedida, Variante, Venta,
)
from .operaciones import PATRONES_IDENTIFICACION, ErrorOperacion, contexto, datos_cliente, dinero, estado_caja
from .peticiones import datos_json, error, error_permiso
from .permisos import (SECCIONES_GESTION, AutorizacionInvalida, SinPermiso, administra_instalacion, auditar, denegar,
                       permisos_de, requiere, resolver_autorizante, ventas_visibles)
from .respaldos import empaquetar_respaldo
from .ventas import (calcular_importes, confirmar_venta, exige_receta, pendientes_control, identificador_valido, obtener_pedido, preparar_lineas,
                     precio_topping_adicional, receta_para)
from .venta_sri import datos_ride_sri


logger = logging.getLogger(__name__)


class FormularioProducto(forms.Form):
    nombre = forms.CharField(max_length=80)
    categoria = forms.CharField(max_length=40)
    subcategoria = forms.CharField(max_length=40, required=False)
    precio = forms.IntegerField(min_value=0, max_value=99999)
    activo = forms.BooleanField(required=False)
    visible_en_menu = forms.BooleanField(required=False)
    tipo = forms.ChoiceField(choices=TipoProducto.choices, required=False)
    codigo = forms.CharField(max_length=25, required=False)
    tarifa = forms.ModelChoiceField(queryset=TarifaIVA.objects.all(), required=False)
    control = forms.ChoiceField(choices=[('receta', 'Por receta'), ('unidad', 'Por unidad')], required=False)


class FormularioConfiguracion(forms.ModelForm):
    class Meta:
        model = Configuracion
        fields = ['negocio', 'terminal', 'pago_predeterminado', 'descuento_maximo', 'exigir_receta', 'aviso_privacidad']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['pago_predeterminado'] = forms.ChoiceField(choices=medios_activos())
        self.fields['descuento_maximo'] = forms.IntegerField(min_value=0, max_value=100)
        self.fields['aviso_privacidad'] = forms.CharField(max_length=600, required=False)


def medios_activos():
    return list(FormaPago.objects.filter(activa=True).order_by('id').values_list('codigo', 'nombre'))


def configuracion():
    return Configuracion.objects.filter(pk=1).first() or Configuracion(pk=1)


def respaldo_anterior():
    ruta = settings.HELADERIA_RESPALDO_ANTERIOR
    return Path(ruta) if ruta else None


@never_cache
@require_GET
@requiere('ajustes.editar')
def descargar_respaldo_anterior(request):
    ruta = respaldo_anterior()
    if ruta is None:
        raise Http404
    try:
        archivo = ruta.open('rb')
    except FileNotFoundError as exc:
        raise Http404 from exc
    return FileResponse(archivo, as_attachment=True, filename='MoccaCream-respaldo-anterior.sqlite3',
                        content_type='application/vnd.sqlite3')


@never_cache
@require_GET
@requiere('ajustes.editar')
def descargar_respaldo(request):
    ctx = contexto(request)
    if not administra_instalacion(ctx):
        return denegar(request, 'El respaldo de toda la instalación requiere la cuenta de Administración principal.', 'ajustes.editar')
    fecha = timezone.localtime().strftime('%Y-%m-%d_%H-%M-%S')
    nombre = f'MoccaCream-respaldo-{fecha}.zip'
    try:
        archivo = empaquetar_respaldo(connection.settings_dict['NAME'])
    except (OSError, sqlite3.Error):
        logger.exception('No se pudo generar el respaldo de la instalación de MoccaCream')
        return HttpResponse('No se pudo generar el respaldo. Vuelve a intentarlo.', status=503, content_type='text/plain; charset=utf-8')
    try:
        auditar('ajustes.respaldo', 'Generó un respaldo de la instalación.', ctx, archivo=nombre)
    except BaseException:
        archivo.close()
        raise
    return FileResponse(archivo, as_attachment=True, filename=nombre, content_type='application/zip')


def datos_configuracion(config):
    return {campo: getattr(config, campo) for campo in FormularioConfiguracion.Meta.fields}


def datos_receta(receta):
    return [{'insumo': ingrediente.insumo_id, 'cantidad': float(ingrediente.cantidad)} for ingrediente in receta]


def datos_variante(producto, variante, exigir):
    receta = receta_para(producto, variante)
    return {'id': variante.pk, 'nombre': variante.nombre, 'precio': variante.precio_centavos,
            'principal': variante.principal, 'porcion': float(variante.porcion_base), 'max_sabores': variante.max_sabores,
            'incluidos': variante.toppings_incluidos, 'receta': datos_receta(receta),
            'sin_receta': exigir and not receta, 'confirmada': variante.receta_confirmada,
            'tamano': str(variante.tamano) if variante.tamano_id else ''}


def datos_producto(producto, exigir=None):
    exigir = exige_receta() if exigir is None else exigir
    grupos = []
    for enlace in producto.grupos_asignados.all():
        grupo = enlace.grupo
        opciones = []
        for opcion in grupo.opciones.all():
            extra = opcion.producto_extra
            if opcion.activo and (extra is None or extra.activo):
                opciones.append({'id': opcion.pk, 'nombre': opcion.nombre, 'precio': opcion.precio_extra + (extra.precio_centavos if extra else 0),
                                 'extra': opcion.producto_extra_id, 'insumo': opcion.insumo_id, 'cantidad': float(opcion.cantidad_consumo)})
        grupos.append({'id': grupo.pk, 'nombre': grupo.nombre, 'tipo': grupo.tipo_consumo,
                      'min': grupo.min_seleccion, 'max': grupo.max_seleccion, 'opciones': opciones})
    return {
        'id': producto.pk, 'nombre': producto.nombre, 'categoria': producto.familia.nombre if producto.familia else producto.categoria,
        'precio': producto.precio_centavos, 'activo': producto.activo, 'categoria_activa': bool(producto.familia and producto.familia.activo),
        'subcategoria': producto.subcategoria, 'visible_en_menu': producto.visible_en_menu,
        'tipo': producto.tipo, 'codigo': producto.codigo, 'tarifa': producto.tarifa_id,
        'precio_topping_adicional': precio_topping_adicional(producto),
        'foto': reverse('foto_producto', args=[producto.pk]) if getattr(producto, 'tiene_foto', False) else foto_predeterminada(producto),
        'control': producto.control_inventario,
        'receta': datos_receta(producto.receta.all()), 'grupos': grupos,
        'variantes': [datos_variante(producto, variante, exigir) for variante in producto.variantes.all() if variante.activo],
        'recetas_url': f"{reverse('gestion')}?seccion=recetas&producto={producto.pk}",
        'url': reverse('editar_producto', args=[producto.pk]),
    }


def catalogo(ctx):
    productos = productos_con_foto(ctx).select_related('familia').prefetch_related(
        'receta', 'variantes__receta', 'variantes__tamano__empaques', 'grupos_asignados__grupo__opciones__producto_extra',
    ).order_by('familia__orden', 'id')
    exigir = exige_receta()
    return [datos_producto(producto, exigir) for producto in productos]


def productos_con_foto(ctx):
    return Producto.objects.filter(empresa=ctx.empresa).annotate(
        tiene_foto=Exists(FotoProducto.objects.filter(producto_id=OuterRef('pk'))),
    )


@never_cache
@require_GET
@requiere('venta.cobrar', 'productos.editar')
def foto_producto(request, pk):
    foto = get_object_or_404(FotoProducto, producto_id=pk, producto__empresa=request.ctx.empresa)
    return HttpResponse(bytes(foto.contenido), content_type='image/jpeg', headers={'X-Content-Type-Options': 'nosniff'})


@never_cache
@require_GET
@requiere('venta.cobrar', 'inventario.ver', 'productos.editar', 'ajustes.editar', 'ventas.ver_punto', 'ventas.ver_local')
def caja(request):
    ctx = contexto(request)
    config = configuracion()
    config.negocio = str(ctx.empresa)
    config.terminal = ctx.punto.descripcion
    if settings.HELADERIA_CAJA_SRI_PRUEBAS:
        config.impresion_automatica = False
    metodos = medios_activos()
    if config.pago_predeterminado not in dict(metodos):
        config.pago_predeterminado = metodos[0][0]
    estado = estado_caja(ctx.punto)
    return render(request, 'caja.html', {
        'productos': catalogo(ctx), 'insumos': existencias(ctx), 'metodos': metodos,
        'tipos_productos': TipoProducto.choices, 'unidades_insumo': UnidadMedida.objects.values_list('abreviatura', 'nombre'),
        'tipos_id': TipoIdentificacion.objects.exclude(codigo_sri='07'), 'tarifas': TarifaIVA.objects.all(),
        'contexto': ctx, 'caja_abierta': estado == 'abierta', 'estado_caja': estado,
        'config': config, 'config_json': datos_configuracion(config),
        'permisos_lista': sorted(permisos_de(ctx.operador)),
        'acceso_gestion': any(ctx.puede(permiso) for _, _, permiso in SECCIONES_GESTION),
        'puede_respaldar': administra_instalacion(ctx),
        'respaldo_disponible': ctx.puede('ajustes.editar') and (ruta := respaldo_anterior()) is not None and ruta.is_file(),
    })


@never_cache
@require_http_methods(['GET', 'POST'])
def productos(request):
    ctx = contexto(request)
    if request.method == 'GET':
        estado = estado_caja(ctx.punto)
        return JsonResponse({'productos': catalogo(ctx), 'insumos': existencias(ctx), 'caja_abierta': estado == 'abierta', 'estado_caja': estado})
    return guardar_producto(request, ctx, Producto(empresa=ctx.empresa))


@require_POST
@transaction.atomic
def editar_producto(request, pk):
    ctx = contexto(request)
    return guardar_producto(request, ctx, get_object_or_404(productos_con_foto(ctx), pk=pk))


campo_cantidad = forms.DecimalField(min_value=Decimal('0.001'), max_value=1_000_000, max_digits=12, decimal_places=3)


def obtener_receta(ctx, receta):
    if not isinstance(receta, list) or len(receta) > 30:
        raise ValueError
    cantidades = {}
    for fila in receta:
        if not isinstance(fila, dict):
            raise ValueError
        insumo = fila.get('insumo')
        if not identificador_valido(insumo) or insumo in cantidades or isinstance(fila.get('cantidad'), bool):
            raise ValueError
        cantidades[insumo] = campo_cantidad.clean(fila.get('cantidad'))
    if Insumo.objects.filter(empresa=ctx.empresa, pk__in=cantidades).count() != len(cantidades):
        raise ValueError
    return cantidades


@transaction.atomic
def guardar_producto(request, ctx, producto):
    if not ctx.puede('productos.editar'):
        auditar('permiso.denegado', f'{request.method} {request.path}', ctx, permiso='productos.editar')
        return error('Solo Administración puede editar productos.', status=403)
    try:
        if request.content_type == 'multipart/form-data':
            entrada = json.loads(request.POST.get('producto', ''))
            if not isinstance(entrada, dict):
                raise ValueError
        else:
            entrada = datos_json(request)
        receta = obtener_receta(ctx, entrada['receta']) if 'receta' in entrada else None
    except (ValueError, forms.ValidationError):
        return error('Revisa los datos del producto. La receta requiere insumos distintos y cantidades válidas.')
    formulario = FormularioProducto(entrada)
    if not formulario.is_valid():
        return error('Completa el nombre, la categoría y el tipo e ingresa un precio válido.')
    datos = formulario.cleaned_data
    if not datos['precio'] and (not producto.pk or producto.precio_centavos or datos['activo']):
        return error('Completa el nombre, la categoría y el tipo e ingresa un precio válido.')
    archivo = request.FILES.get('foto')
    try:
        imagen = preparar_foto(archivo) if archivo is not None else None
    except forms.ValidationError as exc:
        return error(exc.messages[0])
    control = datos['control'] or producto.control_inventario
    if control == 'unidad':
        cantidades = list(receta.values()) if receta is not None else list(producto.receta.values_list('cantidad', flat=True)) if producto.pk else []
        if cantidades != [1]:
            return error('El control por unidad requiere un solo insumo, a razón de una unidad por porción.')
    codigo = datos['codigo'] or producto.codigo
    if codigo and Producto.objects.filter(empresa=ctx.empresa, codigo=codigo).exclude(pk=producto.pk).exists():
        return error('Ya existe un producto con ese código.')
    familia, _ = Categoria.objects.get_or_create(empresa=ctx.empresa, nombre=datos['categoria'])
    tipo_anterior = producto.tipo
    precio_anterior = producto.precio_centavos if producto.pk else None
    activo_anterior = producto.activo if producto.pk else None
    producto.nombre = datos['nombre']
    if 'subcategoria' in entrada:
        producto.subcategoria = datos['subcategoria']
    if 'visible_en_menu' in entrada:
        producto.visible_en_menu = datos['visible_en_menu']
    producto.categoria = familia.nombre
    producto.familia = familia
    producto.precio_centavos = datos['precio']
    producto.activo = datos['activo']
    producto.tipo = datos['tipo'] or producto.tipo
    producto.codigo = codigo
    producto.control_inventario = control
    if 'tarifa' in entrada or producto.tarifa_id is None:
        producto.tarifa = datos['tarifa'] or TarifaIVA.objects.filter(porcentaje=0).first()
    producto.save()
    if not producto.codigo:
        producto.codigo = f'P{producto.pk:04}'
        if Producto.objects.filter(empresa=ctx.empresa, codigo=producto.codigo).exclude(pk=producto.pk).exists():
            producto.codigo = f'LOCAL-{producto.pk}'
        producto.save(update_fields=['codigo'])
    if imagen is not None:
        FotoProducto.objects.update_or_create(producto=producto, defaults={'contenido': imagen})
        producto.tiene_foto = True
        auditar('producto.foto', f'Foto de {producto.nombre} actualizada.', ctx, producto=producto.pk)
    Variante.objects.update_or_create(producto=producto, principal=True,
                                      defaults={'precio_centavos': producto.precio_centavos}, create_defaults={
                                          'nombre': 'Porción habitual', 'precio_centavos': producto.precio_centavos,
                                      })
    if receta is not None:
        producto.receta.all().delete()
        IngredienteProducto.objects.bulk_create([IngredienteProducto(producto=producto, insumo_id=insumo, cantidad=cantidad)
                                                  for insumo, cantidad in receta.items()])
    grupo, _ = GrupoOpciones.objects.get_or_create(empresa=ctx.empresa, nombre='Toppings', defaults={'max_seleccion': 4})
    if producto.tipo == TipoProducto.PERSONALIZABLE:
        ProductoGrupo.objects.get_or_create(producto=producto, grupo=grupo)
    elif tipo_anterior == TipoProducto.PERSONALIZABLE:
        ProductoGrupo.objects.filter(producto=producto, grupo=grupo).delete()
    if producto.tipo == TipoProducto.TOPPING:
        Opcion.objects.update_or_create(grupo=grupo, producto_extra=producto,
                                         defaults={'nombre': producto.nombre, 'activo': producto.activo})
    elif tipo_anterior == TipoProducto.TOPPING:
        Opcion.objects.filter(grupo=grupo, producto_extra=producto).update(activo=False)
    if precio_anterior is None:
        auditar('producto.crear', f'Producto {producto.nombre} creado a {dinero(producto.precio_centavos)} USD.', ctx,
                producto=producto.pk, precio=producto.precio_centavos)
    else:
        if precio_anterior != producto.precio_centavos:
            auditar('producto.precio', f'Precio de {producto.nombre}: {dinero(precio_anterior)} → {dinero(producto.precio_centavos)} USD.',
                    ctx, producto=producto.pk, anterior=precio_anterior, nuevo=producto.precio_centavos)
        auditar('producto.editar', f'Producto {producto.nombre} actualizado.', ctx, producto=producto.pk,
                activo_anterior=activo_anterior, activo=producto.activo, receta=receta is not None)
    return JsonResponse(datos_producto(producto))


@require_POST
@requiere('ajustes.editar')
@transaction.atomic
def ajustes(request):
    ctx = contexto(request)
    try:
        actual = configuracion()
        entrada = datos_json(request)
        entrada.setdefault('aviso_privacidad', actual.aviso_privacidad)
        entrada.setdefault('exigir_receta', actual.exigir_receta)
        formulario = FormularioConfiguracion(entrada, instance=actual)
    except ValueError:
        return error('Revisa los datos de la caja.')
    if not formulario.is_valid():
        return error('Completa el nombre y elige un medio de pago válido.')
    config = formulario.save()
    empresa = ctx.empresa
    empresa.nombre_comercial = config.negocio
    empresa.save(update_fields=['nombre_comercial'])
    ctx.punto.descripcion = config.terminal
    ctx.punto.save(update_fields=['descripcion'])
    auditar('ajustes.guardar', 'Ajustes de la caja actualizados.', ctx, **datos_configuracion(config))
    respuesta = datos_configuracion(config)
    if config.exigir_receta:
        respuesta['pendientes'] = pendientes_control(ctx)
    return JsonResponse(respuesta)


def datos_venta(venta):
    pagos = list(venta.pagos.all())
    estado_sri = ''
    if settings.HELADERIA_CAJA_SRI_PRUEBAS:
        facturas = getattr(venta, 'facturas_sri_pruebas', None)
        if facturas is None:
            facturas = venta.comprobantes.filter(sri_caja_pruebas=True)
        factura = next(iter(facturas), None)
        estado_sri = factura.estado_caja_sri if factura else ''
    return {
        'venta': venta.pk, 'folio': f'{venta.pk:06d}', 'total': venta.total_centavos,
        'pago': 'Combinado' if len(pagos) > 1 else pagos[0].forma.nombre if pagos else venta.get_metodo_pago_display(), 'fecha': timezone.localtime(venta.fecha).isoformat(),
        'recibido': venta.recibido_centavos, 'cambio': venta.cambio_centavos, 'estado': venta.get_estado_display(),
        'ride': reverse('ride', args=[venta.token]), 'estado_sri': estado_sri,
    }


@require_POST
@requiere('venta.cobrar')
def cobrar(request):
    try:
        datos = datos_json(request)
        token = UUID(datos['token'])
        metodo = datos['pago']
        lineas = obtener_pedido(datos['pedido'])
        cotizacion = datos.get('total')
        if not isinstance(metodo, str) or not 1 <= len(metodo) <= 16 or (cotizacion is not None and type(cotizacion) is not int):
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError):
        return error('Revisa el pedido y el medio de pago.')
    try:
        autorizante = resolver_autorizante(contexto(request), datos)
        venta = confirmar_venta(request, token, metodo, lineas, cotizacion, datos, autorizante)
    except (SinPermiso, AutorizacionInvalida) as exc:
        return error_permiso(exc)
    except ErrorOperacion as exc:
        return error(str(exc), status=409 if cotizacion is not None else 400)
    except ValueError as exc:
        return error(str(exc))
    return JsonResponse(datos_venta(venta))


MAX_CONSULTAS_CLIENTE = 30
VENTANA_CONSULTAS = 300


@never_cache
@require_GET
@requiere('venta.cobrar')
def buscar_cliente(request):
    """Busca un cliente por su número exacto para autocompletar sus datos al facturar."""
    ctx = contexto(request)
    tipo = request.GET.get('tipo', '')
    identificacion = request.GET.get('identificacion', '').strip()
    patron = PATRONES_IDENTIFICACION.get(tipo)
    if not patron or not re.fullmatch(patron, identificacion) or identificacion == '9999999999999':
        return error('Ingresa una identificación completa y válida.')
    ahora = int(time.time())
    recientes = [marca for marca in request.session.get('consultas_cliente', []) if ahora - marca < VENTANA_CONSULTAS]
    if len(recientes) >= MAX_CONSULTAS_CLIENTE:
        auditar('cliente.limite', 'Se alcanzó el límite de consultas de clientes.', ctx)
        return error('Demasiadas consultas seguidas. Espera unos minutos o escribe los datos a mano.', status=429)
    request.session['consultas_cliente'] = recientes + [ahora]
    cliente = Cliente.objects.filter(empresa=ctx.empresa, identificacion=identificacion).select_related('tipo_identificacion').first()
    if cliente is None:
        return JsonResponse({'cliente': None})
    auditar('cliente.consulta', f'Datos del cliente #{cliente.pk} cargados en la venta.', ctx, cliente=cliente.pk)
    return JsonResponse({'cliente': datos_cliente(cliente)})


@never_cache
@require_GET
@requiere('ventas.ver_punto', 'ventas.ver_local')
def historial(request):
    ctx = contexto(request)
    ventas = ventas_visibles(ctx).exclude(estado=Venta.Estado.BORRADOR).prefetch_related('pagos__forma').order_by('-fecha', '-pk')
    if settings.HELADERIA_CAJA_SRI_PRUEBAS:
        ventas = ventas.prefetch_related(Prefetch('comprobantes', to_attr='facturas_sri_pruebas',
            queryset=ComprobanteElectronico.objects.filter(sri_caja_pruebas=True).only('venta_id', 'estado_sri', 'sri_caja_pruebas')))
    hoy = ventas.filter(fecha__date=timezone.localdate(), estado=Venta.Estado.EMITIDA).aggregate(
        ventas=Count('pk'), total=Sum('total_centavos', default=0),
    )
    folio = request.GET.get('folio', '').strip().removeprefix('#')
    if folio:
        ventas = ventas.filter(pk=int(folio)) if folio.isascii() and folio.isdecimal() and len(folio) <= 18 else ventas.none()
    pago = request.GET.get('pago')
    if pago and len(pago) <= 16:
        ventas = ventas.filter(pagos__forma__codigo=pago)
    fecha = request.GET.get('fecha')
    if fecha:
        try:
            ventas = ventas.filter(fecha__date=date.fromisoformat(fecha))
        except ValueError:
            return error('Selecciona una fecha válida.')
    ventas = ventas.annotate(unidades=Sum('detalles__cantidad', default=0))
    pagina = Paginator(ventas, 12).get_page(request.GET.get('pagina', 1))
    return JsonResponse({'hoy': hoy, 'ventas': [datos_venta(venta) | {'unidades': venta.unidades} for venta in pagina],
                         'pagina': pagina.number, 'paginas': pagina.paginator.num_pages, 'registros': pagina.paginator.count})


@never_cache
@require_GET
@requiere('ventas.ver_punto', 'ventas.ver_local')
def ride(request, token):
    ctx = contexto(request)
    venta = get_object_or_404(ventas_visibles(ctx).select_related('factura'), token=token, factura__isnull=False)
    comprobante = venta.comprobantes.select_related('punto__local').filter(tipo=ComprobanteElectronico.Tipo.FACTURA).first()
    nota = venta.comprobantes.select_related('punto__local').filter(tipo=ComprobanteElectronico.Tipo.NOTA).first()
    if request.GET.get('nota') == '1' and nota:
        comprobante = nota
    lineas = [(detalle.cantidad, detalle.nombre, detalle.toppings, dinero(detalle.importe_centavos - detalle.descuento))
              for detalle in venta.detalles.order_by('id')]
    return render(request, 'ride.html', {
        'venta': venta, 'lineas': lineas, 'documento': comprobante, 'nota': nota, 'total': dinero(venta.total_centavos),
        'sri': datos_ride_sri(request, comprobante),
        'subtotal_0': dinero(venta.subtotal_0), 'subtotal_iva': dinero(venta.subtotal_iva), 'iva': dinero(venta.iva),
        'descuento': dinero(venta.descuento), 'propina': dinero(venta.propina),
        'aviso_privacidad': venta.factura.aviso_privacidad or (configuracion().aviso_privacidad
                                                               if venta.comprador.get('tipo') not in (None, '07') else ''),
        'pagos': [(pago.forma.nombre, dinero(pago.valor), pago.referencia) for pago in venta.pagos.select_related('forma')],
        'recibido': dinero(venta.recibido_centavos) if venta.recibido_centavos is not None else None,
        'cambio': dinero(venta.cambio_centavos) if venta.cambio_centavos is not None else None,
    })


@require_POST
@requiere('ventas.ver_punto', 'ventas.ver_local')
def imprimir(request, token):
    factura = get_object_or_404(Factura, venta__in=ventas_visibles(contexto(request)), venta__token=token)
    Impresion.objects.create(factura=factura)
    return JsonResponse({'estado': 'solicitada'})
