import re
from decimal import Decimal, ROUND_HALF_UP

from django import forms
from django.contrib.auth.hashers import check_password, make_password
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Sum
from django.forms import formset_factory, modelform_factory
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from . import models as m
from .finanzas import finanzas
from .inventario import mover_stock
from .operaciones import ErrorOperacion, contexto, emitir, redondear, saldo_caja, sesion_abierta, simular_emision


CATALOGOS = {
    'empresas': ('Empresas', m.Empresa, ['ruc', 'razon_social', 'nombre_comercial', 'direccion_matriz', 'obligado_contabilidad', 'regimen', 'contribuyente_especial', 'agente_retencion', 'ambiente']),
    'locales': ('Locales', m.Local, ['empresa', 'codigo', 'nombre', 'direccion', 'activo']),
    'puntos': ('Puntos de emisión', m.PuntoEmision, ['local', 'codigo', 'descripcion', 'activo']),
    'operadores': ('Operadores', m.Operador, ['empresa', 'local', 'usuario', 'nombre', 'rol', 'activo']),
    'clientes': ('Clientes', m.Cliente, ['tipo_identificacion', 'identificacion', 'nombre', 'direccion', 'correo', 'telefono']),
    'tipos-identificacion': ('Tipos de identificación', m.TipoIdentificacion, ['codigo_sri', 'nombre']),
    'proveedores': ('Proveedores', m.Proveedor, ['tipo_identificacion', 'identificacion', 'nombre', 'telefono', 'correo', 'activo']),
    'categorias': ('Categorías', m.Categoria, ['nombre', 'orden', 'activo']),
    'iva': ('Tarifas de IVA demo', m.TarifaIVA, ['codigo_sri', 'porcentaje', 'descripcion']),
    'unidades': ('Unidades de medida', m.UnidadMedida, ['nombre', 'abreviatura']),
    'variantes': ('Variantes', m.Variante, ['producto', 'nombre', 'precio_centavos', 'porcion_base', 'max_sabores', 'toppings_incluidos', 'principal', 'activo']),
    'recetas': ('Recetas de variantes', m.RecetaVariante, ['variante', 'insumo', 'cantidad']),
    'grupos': ('Grupos de opciones', m.GrupoOpciones, ['nombre', 'tipo_consumo', 'min_seleccion', 'max_seleccion']),
    'asignaciones': ('Grupos por producto', m.ProductoGrupo, ['producto', 'grupo']),
    'opciones': ('Opciones y toppings', m.Opcion, ['grupo', 'insumo', 'producto_extra', 'nombre', 'precio_extra', 'cantidad_consumo', 'activo']),
    'formas': ('Formas de pago', m.FormaPago, ['codigo', 'codigo_sri', 'nombre', 'activa']),
    'insumos': ('Fichas de insumos', m.Insumo, ['nombre', 'medida', 'tipo', 'minimo', 'costo_unitario', 'activo']),
}

GRUPOS_CATALOGO = {
    'organizacion': ['empresas', 'locales', 'puntos', 'operadores', 'clientes', 'tipos-identificacion', 'formas'],
    'catalogos': ['categorias', 'iva', 'unidades', 'insumos', 'variantes', 'recetas', 'grupos', 'asignaciones', 'opciones'],
    'compras': ['proveedores'],
}

SECCIONES = [('organizacion', 'Organización'), ('catalogos', 'Catálogos'), ('compras', 'Compras'),
             ('pedidos', 'Preparación'), ('documentos', 'Comprobantes')]

RUTAS_EMPRESA = {
    m.Local: 'empresa', m.Operador: 'empresa', m.Cliente: 'empresa', m.Proveedor: 'empresa',
    m.Categoria: 'empresa', m.Insumo: 'empresa', m.GrupoOpciones: 'empresa', m.Producto: 'empresa',
    m.PuntoEmision: 'local__empresa', m.Variante: 'producto__empresa', m.RecetaVariante: 'variante__producto__empresa',
    m.ProductoGrupo: 'producto__empresa', m.Opcion: 'grupo__empresa',
}


def registros(modelo, ctx):
    filtro = RUTAS_EMPRESA.get(modelo)
    if ctx.operador.pk == 1 and modelo in (m.Empresa, m.Local, m.PuntoEmision, m.Operador):
        return modelo.objects.all()
    if modelo is m.Empresa:
        return modelo.objects.filter(pk=ctx.empresa.pk)
    return modelo.objects.filter(**{filtro: ctx.empresa}) if filtro else modelo.objects.all()


def recursos_autorizados(seccion, ctx):
    if ctx.puede():
        return GRUPOS_CATALOGO.get(seccion, [])
    if seccion == 'compras' and ctx.puede(m.Operador.Rol.BODEGA):
        return ['proveedores']
    return []


def formulario_catalogo(recurso, ctx, datos=None, instancia=None):
    _, modelo, campos = CATALOGOS[recurso]
    formulario = modelform_factory(modelo, fields=campos)(datos, instance=instancia)
    for campo in formulario.fields.values():
        if isinstance(campo, forms.ModelChoiceField):
            campo.queryset = registros(campo.queryset.model, ctx)
    if recurso == 'operadores':
        formulario.fields['clave'] = forms.CharField(label='Clave de acceso', min_length=8, max_length=128, required=False,
                                                     widget=forms.PasswordInput, help_text='Déjala vacía para conservar la clave actual.')
    if recurso == 'formas' and instancia:
        formulario.fields['codigo'].disabled = True
    if recurso in ('variantes', 'opciones'):
        campo = 'precio_centavos' if recurso == 'variantes' else 'precio_extra'
        formulario.fields[campo].label = 'Precio en centavos USD'
    return formulario


def validar_catalogo(recurso, formulario, ctx):
    datos = formulario.cleaned_data
    if recurso in ('locales', 'puntos') and not (datos['codigo'].isascii() and len(datos['codigo']) == 3 and datos['codigo'].isdecimal()):
        raise ErrorOperacion('El código debe tener tres dígitos.')
    if recurso == 'empresas' and not (datos['ruc'].isascii() and len(datos['ruc']) == 13 and datos['ruc'].isdecimal()):
        raise ErrorOperacion('Ingresa un RUC de 13 dígitos para esta empresa demo.')
    if recurso == 'iva' and not 0 <= datos['porcentaje'] <= 100:
        raise ErrorOperacion('La tarifa debe estar entre 0 y 100 %.')
    if recurso == 'grupos' and not datos['min_seleccion'] <= datos['max_seleccion'] <= 20:
        raise ErrorOperacion('El máximo de opciones debe cubrir el mínimo y ser de hasta 20.')
    if recurso == 'recetas' and datos['cantidad'] <= 0:
        raise ErrorOperacion('La receta requiere una cantidad mayor que cero.')
    if recurso in ('variantes', 'opciones', 'insumos') and any(datos.get(k, 0) < 0 for k in ('porcion_base', 'cantidad_consumo', 'minimo', 'costo_unitario')):
        raise ErrorOperacion('Las cantidades y los costos deben ser positivos o cero.')
    if recurso == 'opciones' and datos['producto_extra'] and datos['producto_extra'].tipo != m.TipoProducto.TOPPING:
        raise ErrorOperacion('El producto adicional debe ser del tipo Topping.')
    if recurso == 'operadores':
        if datos['local'] and datos['local'].empresa_id != datos['empresa'].pk:
            raise ErrorOperacion('El local debe pertenecer a la empresa del operador.')
        if formulario.instance.pk == 1 and (not datos['activo'] or datos['rol'] != m.Operador.Rol.ADMIN or datos['empresa'].pk != 1):
            raise ErrorOperacion('El operador inicial debe seguir activo como administrador de la empresa de demostración.')
        if formulario.instance.pk == 1 and datos['clave']:
            raise ErrorOperacion('El acceso inicial es de demostración. Crea otro operador para probar el acceso con clave.')
        if formulario.instance.pk != 1 and not (datos['clave'] or formulario.instance.clave_hash):
            raise ErrorOperacion('Ingresa una clave para el nuevo operador.')
    if recurso in ('locales', 'puntos') and formulario.instance.pk == 1 and not datos['activo']:
        raise ErrorOperacion('El local y el punto inicial deben seguir activos para abrir la demo.')
    if recurso == 'clientes' and (datos['identificacion'] == '9999999999999' or datos['tipo_identificacion'].codigo_sri == '07'
            or m.Cliente.objects.filter(pk=formulario.instance.pk, identificacion='9999999999999').exists()):
        raise ErrorOperacion('El registro de consumidor final se gestiona automáticamente.')
    if recurso == 'formas' and (not re.fullmatch(r'[a-z][a-z0-9_-]{0,15}', datos['codigo'])
            or (datos['codigo'] == 'efectivo' and not datos['activa'])):
        raise ErrorOperacion('Usa un código en minúsculas y conserva efectivo como medio activo.')
    if recurso == 'grupos' and m.GrupoOpciones.objects.filter(empresa=ctx.empresa, nombre=datos['nombre']).exclude(pk=formulario.instance.pk).exists():
        raise ErrorOperacion('Ya existe un grupo con ese nombre.')


@transaction.atomic
def guardar_catalogo(recurso, formulario, ctx):
    validar_catalogo(recurso, formulario, ctx)
    objeto = formulario.save(commit=False)
    if recurso in ('categorias', 'clientes', 'proveedores', 'grupos', 'insumos'):
        objeto.empresa = ctx.empresa
    if recurso == 'insumos':
        objeto.unidad = objeto.medida.abreviatura
    if recurso == 'operadores' and formulario.cleaned_data['clave']:
        objeto.clave_hash = make_password(formulario.cleaned_data['clave'])
    if recurso in ('categorias', 'clientes', 'proveedores', 'insumos'):
        modelo = type(objeto)
        campo = 'identificacion' if recurso in ('clientes', 'proveedores') else 'nombre'
        if modelo.objects.filter(empresa=ctx.empresa, **{campo: getattr(objeto, campo)}).exclude(pk=objeto.pk).exists():
            raise ErrorOperacion('Ya existe un registro con esos datos para esta empresa.')
    objeto.save()
    if recurso == 'variantes' and objeto.principal:
        m.Producto.objects.filter(pk=objeto.producto_id).update(precio_centavos=objeto.precio_centavos)


def valor_celda(objeto, campo):
    valor = getattr(objeto, f'get_{campo}_display', lambda: getattr(objeto, campo))()
    if isinstance(valor, bool):
        return 'Sí' if valor else 'No'
    return '—' if valor is None or valor == '' else str(valor)


class FormularioContexto(forms.Form):
    punto = forms.ModelChoiceField(queryset=m.PuntoEmision.objects.filter(activo=True, local__activo=True).select_related('local', 'local__empresa'))
    usuario = forms.CharField(max_length=50, label='Usuario del operador')
    clave = forms.CharField(max_length=128, required=False, widget=forms.PasswordInput)


class FormularioCompra(forms.Form):
    proveedor = forms.ModelChoiceField(queryset=m.Proveedor.objects.none())
    numero_factura = forms.CharField(max_length=25, label='Número de factura del proveedor')
    fecha = forms.DateField(input_formats=['%Y-%m-%d'], widget=forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}))
    iva = forms.DecimalField(label='IVA en USD', min_value=0, max_value=1000000, decimal_places=2, initial=0)

    def __init__(self, *args, ctx, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['proveedor'].queryset = m.Proveedor.objects.filter(activo=True, empresa=ctx.empresa)


class LineaCompra(forms.Form):
    insumo = forms.ModelChoiceField(queryset=m.Insumo.objects.none())
    cantidad = forms.DecimalField(min_value=Decimal('0.001'), max_value=100000000, decimal_places=3)
    costo = forms.DecimalField(label='Costo unitario USD', min_value=0, max_value=100000, decimal_places=4)

    def __init__(self, *args, ctx, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['insumo'].queryset = m.Insumo.objects.filter(activo=True, empresa=ctx.empresa)


LineasCompra = formset_factory(LineaCompra, extra=3, min_num=1, max_num=20, validate_min=True, validate_max=True)


@transaction.atomic
def registrar_compra(ctx, datos, filas):
    if m.Compra.objects.filter(proveedor=datos['proveedor'], numero_factura=datos['numero_factura']).exists():
        raise ErrorOperacion('Esa factura de proveedor ya está registrada.')
    subtotales = [redondear(fila['cantidad'] * fila['costo'] * 100) for fila in filas]
    subtotal = sum(subtotales)
    iva = redondear(datos['iva'] * 100)
    if subtotal + iva > 2_000_000_000:
        raise ErrorOperacion('El total excede el importe permitido.')
    compra = m.Compra.objects.create(empresa=ctx.empresa, local=ctx.local, operador=ctx.operador, proveedor=datos['proveedor'],
                                      numero_factura=datos['numero_factura'], fecha=datos['fecha'], subtotal=subtotal, iva=iva, total=subtotal + iva)
    for fila, importe in zip(filas, subtotales, strict=True):
        insumo = m.Insumo.objects.get(pk=fila['insumo'].pk)
        cantidad, costo = fila['cantidad'], fila['costo']
        saldo = m.StockLocal.objects.filter(insumo=insumo).aggregate(total=Sum('cantidad', default=0))['total']
        detalle = m.DetalleCompra.objects.create(compra=compra, insumo=insumo, cantidad=cantidad, costo_unitario=costo, subtotal=importe)
        costo_anterior = insumo.costo_unitario
        insumo.costo_unitario = ((saldo * costo_anterior + cantidad * costo) / (saldo + cantidad)).quantize(Decimal('.0001'), rounding=ROUND_HALF_UP)
        insumo.save(update_fields=['costo_unitario'])
        mover_stock(ctx, insumo, cantidad, m.TipoMovimiento.COMPRA, detalle_compra=detalle, costo_unitario=costo)
    return compra


@transaction.atomic
def operar_documento(ctx, datos, accion):
    doc = get_object_or_404(m.ComprobanteElectronico.objects.select_related('venta', 'punto__local'),
                           pk=datos.get('documento'), venta__empresa=ctx.empresa, punto__local=ctx.local)
    if accion == 'reintentar':
        if doc.estado_sri != 'autorizado':
            simular_emision(doc)
        return 'Documento autorizado en la simulación.'
    if accion == 'enviar':
        if doc.venta.estado == m.Venta.Estado.ANULADA:
            raise ErrorOperacion('Los comprobantes de ventas anuladas conservan su estado.')
        doc.estado_sri = 'enviado'
        doc.intentos += 1
        doc.numero_autorizacion = ''
        doc.fecha_autorizacion = None
        doc.mensajes_sri = 'Recepción de demostración registrada.'
        doc.save(update_fields=['estado_sri', 'intentos', 'numero_autorizacion', 'fecha_autorizacion', 'mensajes_sri'])
        return 'Recepción de demostración registrada.'
    if accion == 'rechazar':
        if doc.venta.estado == m.Venta.Estado.ANULADA:
            raise ErrorOperacion('Los comprobantes de ventas anuladas conservan su estado.')
        simular_emision(doc, 'rechazado')
        return 'Rechazo de demostración registrado.'
    if accion == 'correo':
        if doc.estado_sri != 'autorizado' or not doc.venta.comprador.get('correo'):
            raise ErrorOperacion('Se necesita un comprobante autorizado en demo y un correo registrado.')
        doc.enviado_correo = True
        doc.save(update_fields=['enviado_correo'])
        return 'Envío por correo simulado y registrado.'
    venta = doc.venta
    motivo = (datos.get('motivo') or '').strip()
    if doc.tipo != m.ComprobanteElectronico.Tipo.FACTURA or venta.estado == m.Venta.Estado.ANULADA:
        raise ErrorOperacion('La venta ya tiene una anulación o el documento no es una factura.')
    if doc.estado_sri != 'autorizado' or not 1 <= len(motivo) <= 300:
        raise ErrorOperacion('Necesitas una factura autorizada en demo y un motivo para la nota de crédito.')
    if venta.punto_id != ctx.punto.pk:
        raise ErrorOperacion('Selecciona el punto que registró la venta para anularla.')
    efectivo = sum(pago.valor for pago in venta.pagos.filter(forma__codigo=m.MetodoPago.EFECTIVO))
    sesion = sesion_abierta(ctx.punto)
    if efectivo and (not sesion or sesion.fecha_operativa != timezone.localdate() or saldo_caja(sesion) < efectivo):
        raise ErrorOperacion('El turno de hoy debe estar abierto y tener suficiente efectivo para registrar la devolución.')
    if efectivo:
        m.MovimientoCaja.objects.create(sesion=sesion, operador=ctx.operador, venta=venta, tipo='devolucion', monto=-efectivo, motivo=motivo[:200])
    if datos.get('reponer'):
        for mov in m.MovimientoInventario.objects.filter(venta=venta, tipo=m.TipoMovimiento.VENTA).select_related('insumo'):
            mover_stock(ctx, mov.insumo, -mov.cantidad, m.TipoMovimiento.ANULACION, venta=venta, detalle=mov.detalle, costo_unitario=mov.costo_unitario)
    nota = emitir(venta, m.ComprobanteElectronico.Tipo.NOTA, original=doc, motivo=motivo)
    venta.estado = m.Venta.Estado.ANULADA
    venta.save(update_fields=['estado'])
    return f'Nota de crédito demo {nota.numero} registrada.'


def url_gestion(seccion, mensaje=''):
    from urllib.parse import urlencode
    return reverse('gestion') + '?' + urlencode({'seccion': seccion, 'mensaje': mensaje})


@never_cache
@require_http_methods(['GET', 'POST'])
def gestion(request):
    seccion = request.GET.get('seccion', 'organizacion')
    if seccion == 'caja':
        return finanzas(request) if request.method == 'POST' else redirect('finanzas')
    ctx = contexto(request)
    if seccion not in dict(SECCIONES):
        seccion = 'organizacion'
    recursos = recursos_autorizados(seccion, ctx)
    recurso = request.GET.get('recurso')
    accion = request.POST.get('accion')
    error = ''
    catalogo = objeto = compra = lineas = None
    cambio = FormularioContexto(initial={'punto': ctx.punto, 'usuario': ctx.operador.usuario})
    if request.method == 'POST' and accion == 'contexto':
        cambio = FormularioContexto(request.POST)
        if cambio.is_valid():
            datos = cambio.cleaned_data
            punto = datos['punto']
            operador = m.Operador.objects.filter(usuario=datos['usuario'], activo=True, empresa=punto.local.empresa).first()
            if (operador and (not operador.local_id or operador.local_id == punto.local_id)
                    and (operador.pk == 1 and not operador.clave_hash or check_password(datos['clave'], operador.clave_hash))):
                request.session['punto_demo'] = punto.pk
                request.session['operador_demo'] = operador.pk
                return redirect('caja')
            error = 'Verifica el punto de emisión, el usuario y la clave del operador.'
    if recurso and recurso in recursos:
        _, modelo, campos = CATALOGOS[recurso]
        editar = request.GET.get('editar')
        listado = registros(modelo, ctx).order_by('pk')
        objeto = get_object_or_404(listado, pk=editar) if editar and editar.isdecimal() else None
        formulario = formulario_catalogo(recurso, ctx, request.POST if accion == 'catalogo' else None, objeto)
        if accion == 'catalogo' and formulario.is_valid():
            try:
                guardar_catalogo(recurso, formulario, ctx)
                return redirect(f'{url_gestion(seccion, "Registro guardado.")}&recurso={recurso}')
            except ErrorOperacion as exc:
                formulario.add_error(None, str(exc))
        pagina = Paginator(listado, 20).get_page(request.GET.get('pagina'))
        visibles = campos[:5]
        catalogo = {'nombre': CATALOGOS[recurso][0], 'form': formulario, 'pagina': pagina,
                    'cabeceras': [formulario.fields[campo].label for campo in visibles],
                    'filas': [(fila.pk, [valor_celda(fila, campo) for campo in visibles]) for fila in pagina]}
    puede_caja = ctx.puede(m.Operador.Rol.CAJA)
    puede_bodega = ctx.puede(m.Operador.Rol.BODEGA)
    if seccion == 'compras' and puede_bodega:
        compra = FormularioCompra(request.POST if accion == 'compra' else None, ctx=ctx, initial={'fecha': timezone.localdate()})
        lineas = LineasCompra(request.POST if accion == 'compra' else None, form_kwargs={'ctx': ctx})
        if accion == 'compra' and compra.is_valid() and lineas.is_valid():
            try:
                registrada = registrar_compra(ctx, compra.cleaned_data, [fila for fila in lineas.cleaned_data if fila])
                return redirect(url_gestion(seccion, f'Compra {registrada.numero_factura} registrada.'))
            except ErrorOperacion as exc:
                compra.add_error(None, str(exc))
    if seccion == 'pedidos' and puede_caja and accion == 'preparacion':
        estado = request.POST.get('estado')
        venta_id = request.POST.get('venta', '')
        if estado in m.Venta.Preparacion.values and venta_id.isdecimal():
            m.Venta.objects.filter(pk=venta_id, punto__local=ctx.local, estado=m.Venta.Estado.EMITIDA).update(preparacion=estado)
            return redirect(url_gestion(seccion, 'Estado de preparación actualizado.'))
        error = 'Selecciona un estado válido.'
    if seccion == 'documentos' and puede_caja and accion in ('reintentar', 'enviar', 'rechazar', 'correo', 'anular'):
        if not request.POST.get('documento', '').isdecimal():
            return HttpResponseForbidden('Documento inválido.')
        try:
            return redirect(url_gestion(seccion, operar_documento(ctx, request.POST, accion)))
        except ErrorOperacion as exc:
            error = str(exc)
    compras = m.Compra.objects.filter(local=ctx.local).select_related('proveedor').prefetch_related('detalles__insumo').order_by('-pk')[:30] if compra else []
    pedidos = m.Venta.objects.filter(punto__local=ctx.local, estado=m.Venta.Estado.EMITIDA).prefetch_related('detalles').order_by('-pk')[:30] if puede_caja and seccion == 'pedidos' else []
    borradores = m.Venta.objects.filter(punto=ctx.punto, estado=m.Venta.Estado.BORRADOR).order_by('-pk')[:30] if puede_caja and seccion == 'pedidos' else []
    documentos = m.ComprobanteElectronico.objects.filter(punto__local=ctx.local).select_related('venta', 'punto__local').order_by('-pk')[:30] if puede_caja and seccion == 'documentos' else []
    return render(request, 'gestion.html', {'ctx': ctx, 'seccion': seccion, 'secciones': SECCIONES, 'cambio': cambio,
        'recursos': [(clave, CATALOGOS[clave][0]) for clave in recursos], 'recurso': recurso, 'objeto': objeto, 'catalogo': catalogo,
        'error': error, 'mensaje': request.GET.get('mensaje', ''), 'compra': compra, 'lineas': lineas, 'compras': compras,
        'puede_caja': puede_caja, 'puede_bodega': puede_bodega, 'pedidos': pedidos, 'estados': m.Venta.Preparacion.choices,
        'documentos': documentos, 'borradores': borradores})


@never_cache
@require_GET
def xml_demo(request, pk):
    ctx = contexto(request)
    if not ctx.puede(m.Operador.Rol.CAJA):
        return HttpResponseForbidden()
    doc = get_object_or_404(m.ComprobanteElectronico.objects.select_related('punto__local'), pk=pk, punto__local=ctx.local)
    respuesta = HttpResponse(doc.xml_demo, content_type='application/xml; charset=utf-8')
    respuesta['Content-Disposition'] = f'attachment; filename="DEMO-{doc.tipo}-{doc.numero}.xml"'
    return respuesta
