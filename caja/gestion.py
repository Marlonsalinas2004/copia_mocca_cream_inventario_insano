from datetime import date
import re
from decimal import Decimal, ROUND_HALF_UP

from django import forms
from django.contrib.auth.hashers import make_password
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, F, Max, Q, Sum
from django.forms import formset_factory, modelform_factory
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods

from . import models as m
from .finanzas import finanzas
from .gestion_sri import panel_sri
from .inventario import fraccion_invalida, mensaje_unidades, mover_stock
from .recetas import panel_conteo, panel_recetas
from .acceso import validar_clave, validar_pin
from .peticiones import coincide
from .operaciones import ErrorOperacion, contexto, dinero, emitir, redondear, saldo_caja, sesion_abierta
from .permisos import (PERMISOS, PERMISOS_POR_ROL, SECCIONES_GESTION, Autorizacion, AutorizacionInvalida, RequiereAutorizacion, SinPermiso,
                       administra_instalacion, auditar, comprobantes_visibles, denegar, requiere, resolver_autorizante)


CATALOGOS = {
    'empresas': ('Empresas', m.Empresa, ['ruc', 'razon_social', 'nombre_comercial', 'direccion_matriz', 'obligado_contabilidad', 'regimen', 'contribuyente_especial', 'agente_retencion']),
    'locales': ('Locales', m.Local, ['empresa', 'codigo', 'nombre', 'direccion', 'activo']),
    'puntos': ('Puntos de emisión', m.PuntoEmision, ['local', 'codigo', 'descripcion', 'activo']),
    'operadores': ('Operadores', m.Operador, ['usuario', 'nombre', 'correo', 'rol', 'local', 'activo', 'empresa', 'debe_cambiar_clave']),
    'clientes': ('Clientes', m.Cliente, ['tipo_identificacion', 'identificacion', 'nombre', 'direccion', 'correo', 'telefono']),
    'tipos-identificacion': ('Tipos de identificación', m.TipoIdentificacion, ['codigo_sri', 'nombre']),
    'proveedores': ('Proveedores', m.Proveedor, ['tipo_identificacion', 'identificacion', 'nombre', 'telefono', 'correo', 'activo']),
    'categorias': ('Categorías', m.Categoria, ['nombre', 'orden', 'activo']),
    'iva': ('Tarifas de IVA', m.TarifaIVA, ['codigo_sri', 'porcentaje', 'descripcion']),
    'unidades': ('Unidades de medida', m.UnidadMedida, ['nombre', 'abreviatura']),
    'variantes': ('Variantes', m.Variante, ['producto', 'nombre', 'tamano', 'precio_centavos', 'porcion_base', 'max_sabores', 'toppings_incluidos', 'principal', 'receta_confirmada', 'activo']),
    'recetas': ('Recetas de variantes', m.RecetaVariante, ['variante', 'insumo', 'cantidad']),
    'grupos': ('Grupos de opciones', m.GrupoOpciones, ['nombre', 'tipo_consumo', 'min_seleccion', 'max_seleccion']),
    'asignaciones': ('Grupos por producto', m.ProductoGrupo, ['producto', 'grupo']),
    'opciones': ('Opciones y toppings', m.Opcion, ['grupo', 'insumo', 'producto_extra', 'nombre', 'precio_extra', 'cantidad_consumo', 'activo']),
    'formas': ('Formas de pago', m.FormaPago, ['codigo', 'codigo_sri', 'nombre', 'activa']),
    'insumos': ('Fichas de insumos', m.Insumo, ['nombre', 'medida', 'tipo', 'presentacion', 'contenido_presentacion', 'minimo', 'costo_unitario', 'activo']),
}

GRUPOS_CATALOGO = {
    'organizacion': ['empresas', 'locales', 'puntos', 'operadores', 'tipos-identificacion', 'formas'],
    'catalogos': ['categorias', 'iva', 'unidades', 'insumos', 'variantes', 'recetas', 'grupos', 'asignaciones', 'opciones'],
    'compras': ['proveedores'],
}

SECCIONES = SECCIONES_GESTION
PERMISO_SECCION = {codigo: permiso for codigo, _, permiso in SECCIONES}

# Columnas que se muestran en la tabla de cada catálogo (por defecto, los primeros cinco campos del formulario).
COLUMNAS = {'operadores': ['usuario', 'nombre', 'rol', 'local', 'activo', 'ultimo_acceso']}

RUTAS_EMPRESA = {
    m.Local: 'empresa', m.Operador: 'empresa', m.Cliente: 'empresa', m.Proveedor: 'empresa',
    m.Categoria: 'empresa', m.Insumo: 'empresa', m.Tamano: 'empresa', m.GrupoOpciones: 'empresa', m.Producto: 'empresa',
    m.PuntoEmision: 'local__empresa', m.Variante: 'producto__empresa', m.RecetaVariante: 'variante__producto__empresa',
    m.ProductoGrupo: 'producto__empresa', m.Opcion: 'grupo__empresa',
}


def registros(modelo, ctx):
    filtro = RUTAS_EMPRESA.get(modelo)
    if administra_instalacion(ctx) and modelo in (m.Empresa, m.Local, m.PuntoEmision, m.Operador):
        return modelo.objects.all()
    if modelo is m.Empresa:
        return modelo.objects.filter(pk=ctx.empresa.pk)
    return modelo.objects.filter(**{filtro: ctx.empresa}) if filtro else modelo.objects.all()


def recursos_autorizados(seccion, ctx):
    permiso = PERMISO_SECCION.get(seccion)
    return GRUPOS_CATALOGO.get(seccion, []) if permiso and ctx.puede(permiso) else []


def secciones_visibles(ctx):
    return [(codigo, etiqueta) for codigo, etiqueta, permiso in SECCIONES if ctx.puede(permiso)]


class CampoDolares(forms.DecimalField):
    """Se escribe en dólares (3.60) y se guarda en centavos (360), como el resto de importes del sistema."""

    def __init__(self, **kwargs):
        super().__init__(min_value=0, max_value=99999, max_digits=7, decimal_places=2, **kwargs)
        self.widget.attrs.update({'step': '0.01', 'inputmode': 'decimal'})

    def prepare_value(self, value):
        return (Decimal(value) / 100).quantize(Decimal('0.01')) if isinstance(value, int) else value

    def clean(self, value):
        dolares = super().clean(value)
        return None if dolares is None else int((dolares * 100).to_integral_value(rounding=ROUND_HALF_UP))

    def has_changed(self, initial, data):
        try:
            return self.clean(data) != initial
        except forms.ValidationError:
            return True


def formulario_catalogo(recurso, ctx, datos=None, instancia=None):
    _, modelo, campos = CATALOGOS[recurso]
    formulario = modelform_factory(modelo, fields=campos)(datos, instance=instancia)
    for campo in formulario.fields.values():
        if isinstance(campo, forms.ModelChoiceField):
            campo.queryset = registros(campo.queryset.model, ctx)
    if recurso == 'operadores':
        formulario.fields['clave'] = forms.CharField(label='Clave temporal', max_length=128, required=False, strip=False,
                                                     widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
                                                     help_text='Déjala vacía para conservar la actual. El operador deberá cambiarla al ingresar.')
        formulario.fields['pin'] = forms.CharField(label='PIN temporal (4 a 6 dígitos)', max_length=6, required=False,
                                                   widget=forms.PasswordInput(attrs={'inputmode': 'numeric', 'autocomplete': 'new-password'}),
                                                   help_text='Opcional. Sirve para ingresar y autorizar acciones rápidamente.')
        formulario.fields['rol'].help_text = 'Asigna el rol con menos privilegios que permita hacer el trabajo.'
        formulario.fields['activo'].help_text = 'Desactiva a quien deja el negocio: su historial se conserva.'
        if instancia is None:
            formulario.initial.setdefault('rol', m.Operador.Rol.CAJA)
    if recurso == 'formas' and instancia:
        formulario.fields['codigo'].disabled = True
    if recurso in ('variantes', 'opciones'):
        campo = 'precio_centavos' if recurso == 'variantes' else 'precio_extra'
        formulario.fields[campo] = CampoDolares(label='Precio (USD)' if recurso == 'variantes' else 'Precio adicional (USD)',
                                                help_text='En dólares, por ejemplo 3.60.' if recurso == 'variantes'
                                                else 'En dólares. 0 si no tiene recargo.')
    if recurso == 'variantes':
        formulario.fields['porcion_base'].label = 'Porción base'
        formulario.fields['max_sabores'].label = 'Máximo de sabores'
        formulario.fields['toppings_incluidos'].label = 'Opciones incluidas'
    return formulario


def validar_catalogo(recurso, formulario, ctx):
    datos = formulario.cleaned_data
    if recurso == 'insumos' and datos.get('medida') and fraccion_invalida(
            datos['medida'].abreviatura, datos.get('minimo'), datos.get('contenido_presentacion')):
        raise ErrorOperacion(mensaje_unidades(datos['nombre']))
    if recurso in ('recetas', 'opciones') and datos.get('insumo') and fraccion_invalida(
            datos['insumo'].unidad, datos.get('cantidad'), datos.get('cantidad_consumo')):
        raise ErrorOperacion(mensaje_unidades(datos['insumo'].nombre))
    if recurso in ('locales', 'puntos') and not (datos['codigo'].isascii() and len(datos['codigo']) == 3 and datos['codigo'].isdecimal()):
        raise ErrorOperacion('El código debe tener tres dígitos.')
    if recurso == 'empresas' and datos['ruc'] and not re.fullmatch(r'[0-9]{13}', datos['ruc']):
        raise ErrorOperacion('Ingresa un RUC de 13 dígitos.')
    if recurso == 'iva' and not 0 <= datos['porcentaje'] <= 100:
        raise ErrorOperacion('La tarifa debe estar entre 0 y 100 %.')
    if recurso == 'grupos' and not datos['min_seleccion'] <= datos['max_seleccion'] <= 20:
        raise ErrorOperacion('El máximo de opciones debe cubrir el mínimo y ser de hasta 20.')
    if recurso == 'recetas' and datos['cantidad'] <= 0:
        raise ErrorOperacion('La receta requiere una cantidad mayor que cero.')
    if recurso == 'insumos' and datos['presentacion'] and not datos['contenido_presentacion']:
        raise ErrorOperacion('Indica cuántas unidades trae cada presentación, por ejemplo 3785 ml por galón.')
    if recurso in ('variantes', 'opciones', 'insumos') and any(datos.get(k, 0) < 0 for k in ('porcion_base', 'cantidad_consumo', 'minimo', 'costo_unitario', 'contenido_presentacion')):
        raise ErrorOperacion('Las cantidades y los costos deben ser positivos o cero.')
    if recurso == 'opciones' and datos['producto_extra'] and datos['producto_extra'].tipo != m.TipoProducto.TOPPING:
        raise ErrorOperacion('El producto adicional debe ser del tipo Topping.')
    if recurso == 'operadores':
        validar_operador(formulario, ctx)
    if recurso in ('locales', 'puntos') and formulario.instance.pk == 1 and not datos['activo']:
        raise ErrorOperacion('El local y el punto inicial deben seguir activos para abrir la caja.')
    if recurso == 'clientes' and (datos['identificacion'] == '9999999999999' or datos['tipo_identificacion'].codigo_sri == '07'
            or m.Cliente.objects.filter(pk=formulario.instance.pk, identificacion='9999999999999').exists()):
        raise ErrorOperacion('El registro de consumidor final se gestiona automáticamente.')
    if recurso == 'formas' and (not re.fullmatch(r'[a-z][a-z0-9_-]{0,15}', datos['codigo'])
            or (datos['codigo'] == 'efectivo' and not datos['activa'])):
        raise ErrorOperacion('Usa un código en minúsculas y conserva efectivo como medio activo.')
    if recurso == 'grupos' and m.GrupoOpciones.objects.filter(empresa=ctx.empresa, nombre=datos['nombre']).exclude(pk=formulario.instance.pk).exists():
        raise ErrorOperacion('Ya existe un grupo con ese nombre.')


def validar_operador(formulario, ctx):
    datos = formulario.cleaned_data
    instancia = formulario.instance
    if datos['local'] and datos['local'].empresa_id != datos['empresa'].pk:
        raise ErrorOperacion('El local debe pertenecer a la empresa del operador.')
    try:
        if datos.get('clave'):
            validar_clave(datos['clave'], datos['usuario'])
        if datos.get('pin'):
            validar_pin(datos['pin'])
    except forms.ValidationError as exc:
        raise ErrorOperacion(exc.messages[0]) from None
    if not instancia.pk and not (datos.get('clave') or datos.get('pin')):
        raise ErrorOperacion('Asigna una clave o un PIN temporal al nuevo operador.')
    # La instancia ya trae los datos del formulario: se compara con lo guardado en la base.
    guardado = m.Operador.objects.filter(pk=instancia.pk).values('rol', 'activo', 'empresa_id').first() if instancia.pk else None
    if guardado and instancia.pk == ctx.operador.pk and (datos['rol'] != guardado['rol'] or not datos['activo']):
        raise ErrorOperacion('No puedes cambiar tu propio rol ni desactivarte. Pide a otro administrador que lo haga.')
    era_admin = guardado and guardado['activo'] and guardado['rol'] == m.Operador.Rol.ADMIN
    sigue_admin = datos['activo'] and datos['rol'] == m.Operador.Rol.ADMIN and datos['empresa'].pk == (guardado or {}).get('empresa_id')
    if era_admin and not sigue_admin and not m.Operador.objects.filter(
            empresa_id=guardado['empresa_id'], rol=m.Operador.Rol.ADMIN, activo=True).exclude(pk=instancia.pk).exists():
        raise ErrorOperacion('La empresa debe conservar al menos un administrador activo.')


def guardar_operador(formulario, ctx):
    objeto = formulario.instance
    datos = formulario.cleaned_data
    anterior = m.Operador.objects.filter(pk=objeto.pk).values('rol', 'activo', 'local_id', 'empresa_id').first() if objeto.pk else None
    cambios = [campo for campo in ('rol', 'activo', 'local_id', 'empresa_id') if anterior and anterior[campo] != getattr(objeto, campo)]
    credenciales = [nombre for nombre, campo in (('clave', 'clave'), ('PIN', 'pin')) if datos.get(campo)]
    if datos.get('clave'):
        objeto.clave_hash = make_password(datos['clave'])
    if datos.get('pin'):
        objeto.pin_hash = make_password(datos['pin'])
    propio = objeto.pk == ctx.operador.pk
    if credenciales and not propio:
        objeto.debe_cambiar_clave = True
    if credenciales or (anterior and cambios):
        objeto.bloqueado_hasta = None
        objeto.intentos_fallidos = 0
    revocar = bool(anterior and (cambios or credenciales))
    objeto.save()
    if revocar:
        m.Operador.objects.filter(pk=objeto.pk).update(version_sesion=F('version_sesion') + 1)
    detalle = {'rol': objeto.rol, 'activo': objeto.activo, 'cambios': cambios, 'credenciales': credenciales}
    if anterior is None:
        auditar('operador.crear', f'Operador {objeto.usuario} creado con rol {objeto.get_rol_display()}.', ctx, operador_afectado=objeto.pk, **detalle)
    else:
        textos = []
        if 'rol' in cambios:
            textos.append(f'rol {m.Operador.Rol(anterior["rol"]).label} → {objeto.get_rol_display()}')
        if 'activo' in cambios:
            textos.append('activado' if objeto.activo else 'desactivado')
        if credenciales:
            textos.append(f'{" y ".join(credenciales)} restablecido')
        auditar('operador.editar', f'Operador {objeto.usuario}: {", ".join(textos) or "datos actualizados"}.', ctx,
                operador_afectado=objeto.pk, anterior=anterior, **detalle)
    return objeto


@transaction.atomic
def guardar_catalogo(recurso, formulario, ctx):
    validar_catalogo(recurso, formulario, ctx)
    if recurso == 'operadores':
        return guardar_operador(formulario, ctx)
    objeto = formulario.save(commit=False)
    if recurso in ('categorias', 'clientes', 'proveedores', 'grupos', 'insumos'):
        objeto.empresa = ctx.empresa
    if recurso == 'insumos':
        objeto.unidad = objeto.medida.abreviatura
    if recurso in ('categorias', 'clientes', 'proveedores', 'insumos'):
        modelo = type(objeto)
        campo = 'identificacion' if recurso in ('clientes', 'proveedores') else 'nombre'
        if modelo.objects.filter(empresa=ctx.empresa, **{campo: getattr(objeto, campo)}).exclude(pk=objeto.pk).exists():
            raise ErrorOperacion('Ya existe un registro con esos datos para esta empresa.')
    nuevo = objeto.pk is None
    objeto.save()
    if recurso == 'variantes' and objeto.principal:
        m.Producto.objects.filter(pk=objeto.producto_id).update(precio_centavos=objeto.precio_centavos)
    cambios = sorted(formulario.changed_data)
    # La bitácora no se puede borrar: de los clientes solo se guarda el número interno, no sus datos personales.
    nombre = f'#{objeto.pk}' if recurso == 'clientes' else str(objeto)[:120]
    auditar('catalogo.crear' if nuevo else 'catalogo.editar',
            f'{CATALOGOS[recurso][0]}: {"creado" if nuevo else "editado"} «{nombre}».', ctx,
            recurso=recurso, registro=objeto.pk, campos=cambios)
    return objeto


def valor_celda(objeto, campo):
    valor = getattr(objeto, f'get_{campo}_display', lambda: getattr(objeto, campo))()
    if campo in ('precio_centavos', 'precio_extra'):
        if campo == 'precio_centavos' and not valor and not objeto.producto.activo:
            return 'Pendiente'
        return f'${dinero(valor)}'
    if isinstance(valor, bool):
        return 'Sí' if valor else 'No'
    if hasattr(valor, 'tzinfo'):
        return timezone.localtime(valor).strftime('%d/%m/%Y %H:%M')
    return '—' if valor is None or valor == '' else str(valor)


def buscar_en_catalogo(listado, columnas, busqueda):
    """Filtra por todas las palabras escritas, en cualquier columna visible del catálogo."""
    if not busqueda.split():
        return listado
    relaciones = [campo for campo in columnas if listado.model._meta.get_field(campo).is_relation]
    return [objeto for objeto in listado.select_related(*relaciones)
            if coincide(' '.join([str(objeto), *(valor_celda(objeto, c) for c in columnas)]), busqueda)]


def cabecera(formulario, modelo, campo):
    if campo in ('precio_centavos', 'precio_extra'):
        return 'Precio (USD)'
    if campo in formulario.fields:
        return formulario.fields[campo].label
    return str(modelo._meta.get_field(campo).verbose_name).capitalize()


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
        self.fields['insumo'].label_from_instance = lambda insumo: f'{insumo.nombre} ({insumo.unidad})'

    def clean(self):
        datos = super().clean()
        if datos.get('insumo') and fraccion_invalida(datos['insumo'].unidad, datos.get('cantidad')):
            self.add_error('cantidad', mensaje_unidades(datos['insumo'].nombre))
        return datos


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
    auditar('compra.registrar', f'Compra {compra.numero_factura} de {compra.proveedor} con {len(filas)} línea(s).', ctx,
            compra=compra.pk, total=compra.total)
    return compra


@transaction.atomic
def anular_venta(ctx, datos, autorizante):
    doc = get_object_or_404(comprobantes_visibles(ctx).select_related('venta', 'punto__local'), pk=datos.get('documento'))
    venta = doc.venta
    # Administración anula directamente; Caja necesita el usuario y la clave de una persona de Administración.
    responsable = Autorizacion(ctx, autorizante).exigir('comprobante.anular', motivo=(
        'Anular una venta requiere la autorización de Administración.'))
    motivo = (datos.get('motivo') or '').strip()
    if not doc.admite_anulacion or venta.estado != m.Venta.Estado.EMITIDA:
        raise ErrorOperacion('El comprobante no corresponde a una venta que pueda anularse.')
    if not 1 <= len(motivo) <= 300:
        raise ErrorOperacion('Ingresa un motivo de hasta 300 caracteres para la anulación.')
    if venta.punto_id != ctx.punto.pk:
        raise ErrorOperacion('Selecciona el punto que registró la venta para anularla.')
    if doc.sri_caja_pruebas:
        # La anulación interna no llega al SRI: la factura electrónica se anula primero en SRI en línea.
        if doc.estado_sri != m.ComprobanteElectronico.AUTORIZADO:
            raise ErrorOperacion('Esta factura aún no está autorizada por el SRI. Espera su autorización para anularla.')
        if not datos.get('anulada_sri'):
            raise ErrorOperacion('Primero anula la factura en SRI en línea (Comprobantes electrónicos → Anulación) '
                                 'y luego confirma aquí que ya lo hiciste.')
        # Fecha y referencia de la anulación en el portal: dejan rastro para cuadrar con SRI en línea.
        try:
            fecha_sri = date.fromisoformat(datos.get('fecha_anulacion_sri') or '')
        except ValueError:
            raise ErrorOperacion('Ingresa la fecha en que quedó anulada la factura en SRI en línea.') from None
        if not doc.fecha_emision <= fecha_sri <= timezone.localdate():
            raise ErrorOperacion('La fecha de anulación en el SRI debe estar entre la emisión de la factura y hoy.')
        referencia_sri = (datos.get('referencia_sri') or '').strip()
        if len(referencia_sri) > 60:
            raise ErrorOperacion('La referencia de la anulación en el SRI admite hasta 60 caracteres.')
        anulacion_sri = {'fecha_anulacion_sri': fecha_sri.isoformat(), 'referencia_sri': referencia_sri}
    else:
        anulacion_sri = {}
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
    auditar('comprobante.anular', f'Venta {doc.numero} anulada con el registro {nota.numero}: {motivo}', ctx,
            autorizado_por=responsable, venta=venta.pk, factura=doc.pk, nota=nota.pk, total=venta.total_centavos,
            vendio=venta.operador_id, repuso_inventario=bool(datos.get('reponer')), **anulacion_sri)
    return f'Anulación {nota.numero} registrada.'


def url_gestion(seccion, mensaje=''):
    from urllib.parse import urlencode
    return reverse('gestion') + '?' + urlencode({'seccion': seccion, 'mensaje': mensaje})


CONSUMIDOR_FINAL = '9999999999999'


def clientes_de(ctx):
    return m.Cliente.objects.filter(empresa=ctx.empresa).exclude(identificacion=CONSUMIDOR_FINAL).select_related('tipo_identificacion')


@transaction.atomic
def anonimizar_cliente(ctx, cliente, motivo):
    """Elimina los datos personales de la ficha. Las facturas ya emitidas conservan su copia por obligación tributaria."""
    cliente.identificacion = f'ELIMINADO-{cliente.pk}'
    cliente.nombre = 'Datos eliminados'
    cliente.direccion = cliente.correo = cliente.telefono = ''
    cliente.save()
    auditar('cliente.anonimizar', f'Datos personales del cliente #{cliente.pk} eliminados: {motivo}', ctx, cliente=cliente.pk)


def panel_clientes(request, ctx):
    """Listado con búsqueda y ficha del cliente con sus compras. Devuelve (datos, redirección)."""
    gestionar = ctx.puede('clientes.gestionar')
    clientes = clientes_de(ctx)
    elegido = request.GET.get('cliente', '')
    if elegido.isdecimal():
        cliente = get_object_or_404(clientes, pk=elegido)
        accion = request.POST.get('accion')
        formulario = formulario_catalogo('clientes', ctx, request.POST if accion == 'cliente' else None, cliente) if gestionar else None
        error = ''
        if request.method == 'POST' and not gestionar:
            return None, denegar(request, 'Solo Administración puede modificar los datos de los clientes.', 'clientes.gestionar')
        if accion == 'cliente' and formulario.is_valid():
            try:
                guardar_catalogo('clientes', formulario, ctx)
                return None, redirect(f'{url_gestion("clientes", "Datos del cliente actualizados.")}&cliente={cliente.pk}')
            except ErrorOperacion as exc:
                formulario.add_error(None, str(exc))
        if accion == 'anonimizar':
            motivo = request.POST.get('motivo', '').strip()
            if cliente.identificacion.startswith('ELIMINADO-'):
                error = 'Los datos de este cliente ya fueron eliminados.'
            elif not 3 <= len(motivo) <= 200:
                error = 'Indica el motivo de la eliminación, por ejemplo «Solicitud del titular».'
            else:
                anonimizar_cliente(ctx, cliente, motivo)
                return None, redirect(url_gestion('clientes', 'Datos personales eliminados. Las facturas emitidas conservan su copia legal.'))
        if request.method == 'GET':
            auditar('cliente.ver', f'Ficha del cliente #{cliente.pk} consultada.', ctx, cliente=cliente.pk)
        ventas = cliente.venta_set.exclude(estado=m.Venta.Estado.BORRADOR).select_related('punto__local').order_by('-fecha')
        resumen = ventas.filter(estado=m.Venta.Estado.EMITIDA).aggregate(compras=Count('pk'), total=Sum('total_centavos', default=0))
        return {'cliente': cliente, 'form': formulario, 'error': error, 'resumen': resumen, 'gestionar': gestionar,
                'eliminado': cliente.identificacion.startswith('ELIMINADO-'),
                'ventas': Paginator(ventas, 15).get_page(request.GET.get('pagina'))}, None
    busqueda = request.GET.get('q', '').strip()[:100]
    if busqueda:
        clientes = clientes.filter(Q(identificacion__startswith=busqueda) | Q(nombre__icontains=busqueda))
    clientes = clientes.annotate(compras=Count('venta', filter=Q(venta__estado=m.Venta.Estado.EMITIDA)),
                                 ultima=Max('venta__fecha')).order_by('nombre', 'pk')
    return {'busqueda': busqueda, 'pagina': Paginator(clientes, 20).get_page(request.GET.get('pagina'))}, None


def panel_auditoria(request, ctx):
    registros_bitacora = m.RegistroAuditoria.objects.filter(empresa=ctx.empresa).select_related('operador', 'autorizado_por', 'punto__local')
    filtro = request.GET.get('accion', '').strip()
    if filtro and re.fullmatch(r'[a-z_.]{1,40}', filtro):
        registros_bitacora = registros_bitacora.filter(accion__startswith=filtro)
    usuario = request.GET.get('usuario', '').strip()[:50]
    if usuario:
        registros_bitacora = registros_bitacora.filter(operador__usuario=usuario)
    busqueda = request.GET.get('q', '').strip()[:100]
    for termino in busqueda.split():
        registros_bitacora = registros_bitacora.filter(descripcion__icontains=termino)
    grupos = sorted({accion.split('.')[0] for accion in m.RegistroAuditoria.objects.filter(empresa=ctx.empresa)
                     .values_list('accion', flat=True).distinct()})
    return {'pagina': Paginator(registros_bitacora, 40).get_page(request.GET.get('pagina')), 'filtro': filtro,
            'usuario': usuario, 'grupos': grupos, 'busqueda': busqueda}


@never_cache
@require_http_methods(['GET', 'POST'])
@requiere(*{permiso for _, _, permiso in SECCIONES})
@sensitive_post_parameters('clave_certificado')
def gestion(request):
    ctx = contexto(request)
    visibles = secciones_visibles(ctx)
    seccion = request.GET.get('seccion') or visibles[0][0]
    if seccion == 'caja':
        return finanzas(request) if request.method == 'POST' else redirect('finanzas')
    if seccion not in PERMISO_SECCION:
        seccion = visibles[0][0]
    if not ctx.puede(PERMISO_SECCION[seccion]):
        return denegar(request, 'Tu rol no tiene acceso a esta sección de Gestión.', PERMISO_SECCION[seccion])
    recursos = recursos_autorizados(seccion, ctx)
    recurso = request.GET.get('recurso')
    accion = request.POST.get('accion')
    error = ''
    autorizar_documento = None
    catalogo = objeto = compra = lineas = auditoria = None
    if recurso and recurso in recursos:
        _, modelo, campos = CATALOGOS[recurso]
        editar = request.GET.get('editar')
        listado = registros(modelo, ctx).order_by('pk')
        if recurso == 'variantes':
            listado = listado.select_related('producto').order_by(
                '-producto__visible_en_menu', 'producto__tipo', 'producto__familia__orden', 'producto_id', 'pk',
            )
        objeto = get_object_or_404(listado, pk=editar) if editar and editar.isdecimal() else None
        formulario = formulario_catalogo(recurso, ctx, request.POST if accion == 'catalogo' else None, objeto)
        if accion == 'catalogo' and formulario.is_valid():
            try:
                guardar_catalogo(recurso, formulario, ctx)
                return redirect(f'{url_gestion(seccion, "Registro guardado.")}&recurso={recurso}')
            except ErrorOperacion as exc:
                formulario.add_error(None, str(exc))
        columnas = COLUMNAS.get(recurso, campos[:5])
        busqueda = request.GET.get('q', '').strip()[:100]
        pagina = Paginator(buscar_en_catalogo(listado, columnas, busqueda), 20).get_page(request.GET.get('pagina'))
        catalogo = {'nombre': CATALOGOS[recurso][0], 'form': formulario, 'pagina': pagina, 'busqueda': busqueda,
                    'cabeceras': [cabecera(formulario, modelo, campo) for campo in columnas],
                    'filas': [(fila.pk, [valor_celda(fila, campo) for campo in columnas]) for fila in pagina]}
        if recurso == 'operadores':
            admins = listado.filter(rol=m.Operador.Rol.ADMIN, activo=True).count()
            catalogo['aviso'] = (f'Hay {admins} administradores activos. Conviene tener pocos y usar Caja para el trabajo diario.'
                                 if admins > 2 else '')
            catalogo['roles'] = [(etiqueta, sorted(PERMISOS[p] for p in PERMISOS_POR_ROL[valor]))
                                 for valor, etiqueta in m.Operador.Rol.choices]
    if seccion == 'compras':
        compra = FormularioCompra(request.POST if accion == 'compra' else None, ctx=ctx, initial={'fecha': timezone.localdate()})
        lineas = LineasCompra(request.POST if accion == 'compra' else None, form_kwargs={'ctx': ctx})
        if accion == 'compra' and compra.is_valid() and lineas.is_valid():
            try:
                registrada = registrar_compra(ctx, compra.cleaned_data, [fila for fila in lineas.cleaned_data if fila])
                return redirect(url_gestion(seccion, f'Compra {registrada.numero_factura} registrada.'))
            except ErrorOperacion as exc:
                compra.add_error(None, str(exc))
    if seccion == 'documentos' and accion == 'anular':
        if not request.POST.get('documento', '').isdecimal():
            return HttpResponseForbidden('Documento inválido.')
        try:
            autorizante = resolver_autorizante(ctx, request.POST)
            return redirect(url_gestion(seccion, anular_venta(ctx, request.POST, autorizante)))
        except (ErrorOperacion, SinPermiso, AutorizacionInvalida) as exc:
            error = str(exc)
            if isinstance(exc, (RequiereAutorizacion, AutorizacionInvalida)):
                autorizar_documento = int(request.POST['documento'])
    if seccion == 'auditoria':
        auditoria = panel_auditoria(request, ctx)
    sri = None
    if seccion == 'sri':
        sri, respuesta = panel_sri(request, ctx)
        if respuesta is not None:
            return respuesta
    clientes = recetas = conteo = None
    paneles = {'clientes': panel_clientes, 'recetas': panel_recetas, 'conteo': panel_conteo}
    if seccion in paneles:
        datos_panel, respuesta = paneles[seccion](request, ctx)
        if respuesta is not None:
            return respuesta
        clientes, recetas, conteo = (datos_panel if seccion == clave else None for clave in ('clientes', 'recetas', 'conteo'))
    ver_costos = ctx.puede('costos.ver')
    busqueda = request.GET.get('q', '').strip()[:100]
    compras = documentos = None
    if compra:
        listado = m.Compra.objects.filter(local=ctx.local).select_related('proveedor').prefetch_related('detalles__insumo').order_by('-pk')
        for termino in busqueda.split():
            listado = listado.filter(Q(numero_factura__icontains=termino) | Q(proveedor__nombre__icontains=termino)
                                     | Q(detalles__insumo__nombre__icontains=termino)).distinct()
        compras = Paginator(listado, 20).get_page(request.GET.get('pagina'))
    if seccion == 'documentos':
        listado = comprobantes_visibles(ctx).select_related('venta', 'punto__local').order_by('-pk')
        for termino in busqueda.split():
            numero = termino.lstrip('#').split('-')[-1].lstrip('0')
            filtro = Q(venta__comprador__nombre__icontains=termino) | Q(venta__comprador__identificacion__startswith=termino)
            if numero.isdecimal():
                filtro |= Q(secuencial=int(numero)) | Q(venta_id=int(numero))
            listado = listado.filter(filtro)
        documentos = Paginator(listado, 20).get_page(request.GET.get('pagina'))
    return render(request, 'gestion.html', {'ctx': ctx, 'seccion': seccion, 'secciones': visibles,
        'recursos': [(clave, CATALOGOS[clave][0]) for clave in recursos], 'recurso': recurso, 'objeto': objeto, 'catalogo': catalogo,
        'error': error, 'mensaje': request.GET.get('mensaje', ''), 'compra': compra, 'lineas': lineas, 'compras': compras,
        'ver_costos': ver_costos, 'auditoria': auditoria,
        'documentos': documentos, 'busqueda': busqueda, 'autorizar_documento': autorizar_documento, 'clientes': clientes,
        'recetas': recetas, 'conteo': conteo, 'sri': sri})


@never_cache
@require_GET
@requiere('comprobantes.ver')
def xml_demo(request, pk):
    ctx = contexto(request)
    doc = get_object_or_404(comprobantes_visibles(ctx).select_related('punto__local'), pk=pk)
    respuesta = HttpResponse(doc.xml_demo, content_type='application/xml; charset=utf-8')
    prefijo = 'MoccaCream' if doc.es_interno else 'Historial'
    respuesta['Content-Disposition'] = f'attachment; filename="{prefijo}-{doc.tipo}-{doc.numero}.xml"'
    return respuesta
