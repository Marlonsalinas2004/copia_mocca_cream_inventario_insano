"""Recetas por tamaño, tamaños de vaso con su empaque y conteo físico de inventario.

Las vistas de Gestión llaman a panel_recetas y panel_conteo. Cada uno devuelve (datos para la plantilla, respuesta);
si la respuesta no es None (una redirección o un acceso denegado), la vista la devuelve tal cual.
"""
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import urlencode

from django import forms
from django.db import transaction
from django.db.models import Q
from django.forms import formset_factory
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse

from . import models as m
from .inventario import MAX_EXISTENCIA, fraccion_invalida, mensaje_unidades, mover_stock, saldos_local
from .operaciones import ErrorOperacion
from .peticiones import coincide
from .permisos import Autorizacion, AutorizacionInvalida, RequiereAutorizacion, SinPermiso, auditar, resolver_autorizante
from .ventas import receta_para

CANTIDAD = {'min_value': Decimal('0.001'), 'max_value': 1_000_000, 'max_digits': 12, 'decimal_places': 3}


def url(seccion, mensaje='', **parametros):
    return reverse('gestion') + '?' + urlencode({'seccion': seccion, **parametros, **({'mensaje': mensaje} if mensaje else {})})


def sin_ceros(cantidad):
    """1.000 → 1 y 2.500 → 2.5: sin ceros de relleno, que en Ecuador se leen como miles (1.000 = mil)."""
    if cantidad is None:
        return None
    return cantidad.quantize(Decimal(1)) if cantidad == cantidad.to_integral_value() else cantidad.normalize()


def insumos_de(ctx):
    return m.Insumo.objects.filter(empresa=ctx.empresa, activo=True).order_by('tipo', 'nombre')


# --- Formularios ----------------------------------------------------------------------------------

class FilaInsumo(forms.Form):
    insumo = forms.ModelChoiceField(queryset=m.Insumo.objects.none(), required=False, label='Insumo')
    cantidad = forms.DecimalField(required=False, label='Cantidad', **CANTIDAD)

    def __init__(self, *args, insumos, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['insumo'].queryset = insumos
        self.fields['insumo'].label_from_instance = lambda insumo: f'{insumo.nombre} ({insumo.unidad})'

    def clean(self):
        datos = super().clean()
        if bool(datos.get('insumo')) != bool(datos.get('cantidad')):
            raise forms.ValidationError('Completa el insumo y la cantidad, o deja ambos vacíos.')
        if datos.get('insumo') and fraccion_invalida(datos['insumo'].unidad, datos.get('cantidad')):
            self.add_error('cantidad', mensaje_unidades(datos['insumo'].nombre))
        return datos


class FilasBase(forms.BaseFormSet):
    def clean(self):
        if any(self.errors):
            return
        vistos = set()
        for fila in self.forms:
            insumo = fila.cleaned_data.get('insumo')
            if insumo in vistos:
                raise forms.ValidationError(f'{insumo.nombre} aparece dos veces. Suma las cantidades en una sola fila.')
            if insumo:
                vistos.add(insumo)

    def filas(self):
        return [(fila.cleaned_data['insumo'], fila.cleaned_data['cantidad']) for fila in self.forms if fila.cleaned_data.get('insumo')]


FilasInsumo = formset_factory(FilaInsumo, formset=FilasBase, extra=2, max_num=30, validate_max=True)


class FormularioVariante(forms.Form):
    tamano = forms.ModelChoiceField(queryset=m.Tamano.objects.none(), required=False, label='Tamaño y empaque',
                                    empty_label='Sin vaso (se sirve en taza o plato)')
    confirmada = forms.BooleanField(required=False, label='Medidas confirmadas en el local')

    def __init__(self, *args, ctx, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['tamano'].queryset = m.Tamano.objects.filter(empresa=ctx.empresa)


class FormularioOpcion(forms.Form):
    insumo = forms.ModelChoiceField(queryset=m.Insumo.objects.none(), required=False, label='Insumo que consume')
    cantidad = forms.DecimalField(required=False, label='Cantidad', min_value=0, max_value=1_000_000, max_digits=12, decimal_places=3)

    def __init__(self, *args, insumos, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['insumo'].queryset = insumos
        self.fields['insumo'].label_from_instance = lambda insumo: f'{insumo.nombre} ({insumo.unidad})'

    def clean(self):
        datos = super().clean()
        if datos.get('insumo') and fraccion_invalida(datos['insumo'].unidad, datos.get('cantidad')):
            self.add_error('cantidad', mensaje_unidades(datos['insumo'].nombre))
        return datos


class FormularioTamano(forms.ModelForm):
    class Meta:
        model = m.Tamano
        fields = ['linea', 'nombre', 'capacidad_ml', 'onzas', 'orden', 'medida_confirmada']
        labels = {'linea': 'Línea', 'orden': 'Posición en las listas', 'medida_confirmada': 'Medida confirmada en el local'}
        help_texts = {'orden': 'Los tamaños se muestran de menor a mayor número. No afecta recetas, precios ni inventario.'}


# --- Listado de recetas ---------------------------------------------------------------------------

def porciones(receta, saldos):
    if not receta:
        return None
    return min(int(saldos.get(fila.insumo_id, 0) // fila.cantidad) for fila in receta)


def productos_con_recetas(ctx):
    return (m.Producto.objects.filter(empresa=ctx.empresa).exclude(tipo=m.TipoProducto.TOPPING)
            .select_related('familia').prefetch_related('receta__insumo', 'variantes__receta__insumo',
                                                        'variantes__tamano__empaques__insumo')
            .order_by('familia__orden', 'familia__nombre', 'pk'))


def listado_recetas(ctx, filtro, busqueda=''):
    productos = list(productos_con_recetas(ctx))
    saldos = saldos_local(ctx.local)
    filas = []
    for producto in productos:
        variantes = []
        for variante in producto.variantes.all():
            if not variante.activo:
                continue
            receta = receta_para(producto, variante)
            variantes.append({'variante': variante, 'ingredientes': len(receta), 'porciones': porciones(receta, saldos)})
        sin_receta = any(v['ingredientes'] == 0 for v in variantes)
        estimada = any(v['ingredientes'] and not v['variante'].receta_confirmada for v in variantes)
        if filtro == 'sin_receta' and not sin_receta or filtro == 'estimadas' and not estimada:
            continue
        if busqueda and not coincide(f'{producto.nombre} {producto.familia or producto.categoria}', busqueda):
            continue
        filas.append({'producto': producto, 'variantes': variantes, 'sin_receta': sin_receta, 'estimada': estimada})
    resumen = {
        'total': len(productos),
        'confirmados': sum(all(v.receta_confirmada for v in p.variantes.all() if v.activo) for p in productos),
    }
    return {'filas': filas, 'filtro': filtro, 'resumen': resumen, 'busqueda': busqueda}


# --- Editor de un producto ------------------------------------------------------------------------

def formularios_producto(ctx, producto, datos=None):
    insumos = insumos_de(ctx)
    base = list(producto.receta.all())
    bloques = []
    for variante in producto.variantes.filter(activo=True).select_related('tamano').prefetch_related('receta__insumo', 'tamano__empaques__insumo'):
        actuales = list(variante.receta.all()) or base
        inicial = [{'insumo': fila.insumo, 'cantidad': sin_ceros(fila.cantidad)} for fila in actuales]
        bloques.append({
            'variante': variante,
            'form': FormularioVariante(datos, ctx=ctx, prefix=f'v{variante.pk}',
                                       initial={'tamano': variante.tamano, 'confirmada': variante.receta_confirmada}),
            'filas': FilasInsumo(datos, prefix=f'r{variante.pk}', initial=inicial, form_kwargs={'insumos': insumos}),
            'empaque': list(variante.tamano.empaques.all()) if variante.tamano_id else [],
        })
    opciones = []
    for enlace in producto.grupos_asignados.select_related('grupo'):
        for opcion in enlace.grupo.opciones.filter(activo=True, producto_extra__isnull=True).select_related('insumo'):
            opciones.append({'opcion': opcion, 'grupo': enlace.grupo, 'form': FormularioOpcion(
                datos, prefix=f'o{opcion.pk}', insumos=insumos,
                initial={'insumo': opcion.insumo, 'cantidad': sin_ceros(opcion.cantidad_consumo)})})
    return bloques, opciones


@transaction.atomic
def guardar_producto(ctx, producto, bloques, opciones):
    cambios = []
    for bloque in bloques:
        variante = bloque['variante']
        datos = bloque['form'].cleaned_data
        nuevas = bloque['filas'].filas()
        anteriores = {(fila.insumo_id, fila.cantidad) for fila in variante.receta.all()}
        if anteriores != {(insumo.pk, cantidad) for insumo, cantidad in nuevas}:
            variante.receta.all().delete()
            m.RecetaVariante.objects.bulk_create([m.RecetaVariante(variante=variante, insumo=insumo, cantidad=cantidad)
                                                  for insumo, cantidad in nuevas])
            cambios.append(f'receta de {variante.nombre}')
        if (datos['tamano'], datos['confirmada']) != (variante.tamano, variante.receta_confirmada):
            variante.tamano = datos['tamano']
            variante.receta_confirmada = datos['confirmada']
            variante.save(update_fields=['tamano', 'receta_confirmada'])
            cambios.append(f'tamaño o confirmación de {variante.nombre}')
    # La receta general del producto queda reemplazada por las recetas de cada tamaño.
    producto.receta.all().delete()
    for fila in opciones:
        opcion, datos = fila['opcion'], fila['form'].cleaned_data
        cantidad = datos['cantidad'] or Decimal(0)
        if (datos['insumo'], cantidad) != (opcion.insumo, opcion.cantidad_consumo):
            opcion.insumo, opcion.cantidad_consumo = datos['insumo'], cantidad
            opcion.save(update_fields=['insumo', 'cantidad_consumo'])
            cambios.append(f'opción {opcion.nombre}')
    if cambios:
        auditar('receta.editar', f'Receta de {producto.nombre}: {", ".join(cambios)}.'[:300], ctx, producto=producto.pk)
    return cambios


def redondear_cantidad(valor):
    """Las cantidades escaladas se redondean a gramos o mililitros enteros, con un mínimo de 1."""
    return max(valor.quantize(Decimal('1'), rounding=ROUND_HALF_UP), Decimal('1'))


@transaction.atomic
def escalar_receta(ctx, producto, origen):
    """Copia la receta de un tamaño a los demás, proporcional a la capacidad del vaso. Las unidades no se escalan."""
    if origen.tamano_id is None or not origen.receta.exists():
        raise ErrorOperacion('Elige un tamaño con vaso asignado y con receta para usarlo como base.')
    destinos = producto.variantes.filter(activo=True, tamano__isnull=False).exclude(pk=origen.pk).select_related('tamano')
    if not destinos:
        raise ErrorOperacion('No hay otros tamaños con vaso asignado para calcular.')
    base = list(origen.receta.select_related('insumo'))
    for destino in destinos:
        factor = destino.tamano.capacidad_ml / origen.tamano.capacidad_ml
        destino.receta.all().delete()
        m.RecetaVariante.objects.bulk_create([m.RecetaVariante(
            variante=destino, insumo=fila.insumo,
            cantidad=fila.cantidad if fila.insumo.unidad == 'u' else redondear_cantidad(fila.cantidad * factor))
            for fila in base])
        destino.receta_confirmada = False
        destino.save(update_fields=['receta_confirmada'])
    auditar('receta.escalar', f'Receta de {producto.nombre}: tamaños calculados a partir de {origen.nombre}.', ctx,
            producto=producto.pk, origen=origen.pk)
    return len(destinos)


def editor_producto(request, ctx, producto):
    accion = request.POST.get('accion')
    bloques, opciones = formularios_producto(ctx, producto, request.POST if accion == 'receta' else None)
    error = ''
    if accion == 'receta':
        validos = all(b['form'].is_valid() and b['filas'].is_valid() for b in bloques) and all(o['form'].is_valid() for o in opciones)
        if validos:
            cambios = guardar_producto(ctx, producto, bloques, opciones)
            return None, redirect(url('recetas', 'Receta guardada.' if cambios else 'No había cambios que guardar.', producto=producto.pk))
        error = 'Revisa los campos marcados.'
    if accion == 'escalar':
        elegido = request.POST.get('origen', '')
        origen = producto.variantes.filter(pk=elegido, activo=True).first() if elegido.isdecimal() else None
        try:
            if origen is None:
                raise ErrorOperacion('Elige el tamaño base.')
            cantidad = escalar_receta(ctx, producto, origen)
            return None, redirect(url('recetas', f'Se calcularon {cantidad} tamaños a partir de {origen.nombre}. Revísalos y ajústalos.',
                                      producto=producto.pk))
        except ErrorOperacion as exc:
            error = str(exc)
    return {'producto': producto, 'bloques': bloques, 'opciones': opciones, 'error': error,
            'con_vaso': [b['variante'] for b in bloques if b['variante'].tamano_id]}, None


# --- Tamaños --------------------------------------------------------------------------------------

def editor_tamanos(request, ctx):
    tamanos = m.Tamano.objects.filter(empresa=ctx.empresa).prefetch_related('empaques__insumo', 'variantes')
    elegido = request.GET.get('tamano', '')
    tamano = get_object_or_404(tamanos, pk=elegido) if elegido.isdecimal() else None
    datos = request.POST if request.POST.get('accion') == 'tamano' else None
    formulario = FormularioTamano(datos, instance=tamano)
    inicial = [{'insumo': e.insumo, 'cantidad': sin_ceros(e.cantidad)} for e in tamano.empaques.all()] if tamano else []
    # Solo vasos, tapas y demás desechables; se conservan los ya asignados aunque sean de otro tipo.
    asignados = [e.insumo_id for e in tamano.empaques.all()] if tamano else []
    opciones = insumos_de(ctx).filter(Q(tipo=m.TipoInsumo.EMPAQUE) | Q(pk__in=asignados))
    empaque = FilasInsumo(datos, prefix='e', initial=inicial, form_kwargs={'insumos': opciones})
    if datos is not None and formulario.is_valid() and empaque.is_valid():
        if m.Tamano.objects.filter(empresa=ctx.empresa, linea=formulario.cleaned_data['linea'],
                                   nombre=formulario.cleaned_data['nombre']).exclude(pk=getattr(tamano, 'pk', None)).exists():
            formulario.add_error('nombre', 'Ya existe un tamaño con ese nombre en esa línea.')
        else:
            with transaction.atomic():
                objeto = formulario.save(commit=False)
                objeto.empresa = ctx.empresa
                objeto.save()
                objeto.empaques.all().delete()
                m.EmpaqueTamano.objects.bulk_create([m.EmpaqueTamano(tamano=objeto, insumo=i, cantidad=c) for i, c in empaque.filas()])
                auditar('tamano.guardar', f'Tamaño {objeto}: capacidad y empaque actualizados.', ctx, tamano=objeto.pk,
                        capacidad=str(objeto.capacidad_ml))
            return None, redirect(url('recetas', 'Tamaño guardado.', vista='tamanos'))
    return {'tamanos': tamanos, 'tamano': tamano, 'form': formulario, 'empaque': empaque,
            'nuevo': tamano is None and request.GET.get('nuevo') == '1'}, None


def panel_recetas(request, ctx):
    if request.GET.get('vista') == 'tamanos':
        datos, respuesta = editor_tamanos(request, ctx)
        return {'vista': 'tamanos', **(datos or {})}, respuesta
    elegido = request.GET.get('producto', '')
    if elegido.isdecimal():
        producto = get_object_or_404(productos_con_recetas(ctx), pk=elegido)
        datos, respuesta = editor_producto(request, ctx, producto)
        return {'vista': 'producto', **(datos or {})}, respuesta
    filtro = request.GET.get('filtro', '')
    filtro = filtro if filtro in ('sin_receta', 'estimadas') else ''
    return {'vista': 'listado', **listado_recetas(ctx, filtro, request.GET.get('q', '').strip()[:100])}, None


# --- Conteo físico --------------------------------------------------------------------------------

def leer_conteo(datos, insumo):
    """Total contado en la unidad base: presentaciones completas más unidades sueltas. None si la fila quedó vacía."""
    paquetes, sueltas = (datos.get(f'p{insumo.pk}', '').strip(), datos.get(f'u{insumo.pk}', '').strip())
    if not paquetes and not sueltas:
        return None
    try:
        total = Decimal(sueltas.replace(',', '.') or 0)
        if paquetes:
            total += Decimal(paquetes.replace(',', '.')) * insumo.contenido_presentacion
    except ArithmeticError:
        raise ErrorOperacion(f'Revisa la cantidad contada de {insumo.nombre}.') from None
    if not total.is_finite() or not 0 <= total <= MAX_EXISTENCIA:
        raise ErrorOperacion(f'Revisa la cantidad contada de {insumo.nombre}.')
    if fraccion_invalida(insumo.unidad, total):
        raise ErrorOperacion(mensaje_unidades(insumo.nombre))
    return total.quantize(Decimal('0.001'))


@transaction.atomic
def aplicar_conteo(ctx, datos, insumos, autorizante):
    saldos = saldos_local(ctx.local)
    con_historial = set(m.MovimientoInventario.objects.filter(local=ctx.local).values_list('insumo_id', flat=True))
    conteo = [(insumo, total) for insumo in insumos if (total := leer_conteo(datos, insumo)) is not None]
    if not conteo:
        raise ErrorOperacion('Ingresa al menos una cantidad contada.')
    ajustes = [(i, t) for i, t in conteo if i.pk in con_historial and t != saldos.get(i.pk, 0)]
    responsable = ctx.operador
    if ajustes:
        responsable = Autorizacion(ctx, autorizante).exigir(
            'inventario.ajuste', motivo='Corregir existencias con un conteo requiere la autorización de Administración.')
    cambios = []
    for insumo, total in conteo:
        diferencia = total - saldos.get(insumo.pk, 0)
        if not diferencia:
            continue
        tipo = m.TipoMovimiento.AJUSTE if insumo.pk in con_historial else m.TipoMovimiento.APERTURA
        mover_stock(ctx, insumo, diferencia, tipo)
        cambios.append({'insumo': insumo.pk, 'diferencia': str(diferencia), 'tipo': tipo})
    auditar('inventario.conteo', f'Conteo físico: {len(cambios)} insumo(s) actualizados de {len(conteo)} contados.', ctx,
            autorizado_por=responsable, cambios=cambios[:100])
    return len(cambios), len(conteo)


def panel_conteo(request, ctx):
    tipo = request.GET.get('tipo', '')
    insumos = list(insumos_de(ctx).filter(**({'tipo': tipo} if tipo in m.TipoInsumo.values else {})))
    saldos = saldos_local(ctx.local)
    error, autorizar = '', False
    if request.method == 'POST' and request.POST.get('accion') == 'conteo':
        try:
            autorizante = resolver_autorizante(ctx, request.POST)
            cambiados, contados = aplicar_conteo(ctx, request.POST, insumos, autorizante)
            return None, redirect(url('conteo', f'Conteo guardado: {contados} insumo(s) contados, {cambiados} con diferencias.', tipo=tipo))
        except (ErrorOperacion, SinPermiso, AutorizacionInvalida) as exc:
            error = str(exc)
            autorizar = isinstance(exc, (RequiereAutorizacion, AutorizacionInvalida))
    filas = [{'insumo': i, 'saldo': saldos.get(i.pk, Decimal(0)), 'bajo': saldos.get(i.pk, 0) <= i.minimo,
              'paquetes': request.POST.get(f'p{i.pk}', ''), 'sueltas': request.POST.get(f'u{i.pk}', '')} for i in insumos]
    return {'filas': filas, 'tipo': tipo, 'tipos': m.TipoInsumo.choices, 'error': error,
            'pedir_autorizacion': autorizar or not ctx.puede('inventario.ajuste')}, None
