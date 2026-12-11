from collections import Counter
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .inventario import mover_stock, saldos_local
from .models import (
    Configuracion, Detalle, DetalleOpcion, Factura, MetodoPago, Opcion,
    Producto, TipoMovimiento, TipoProducto, Venta,
)
from .permisos import Autorizacion, auditar
from .operaciones import (
    ErrorOperacion, contexto, emitir, guardar_cliente, redondear, registrar_pagos, sesion_abierta,
    validar_comprador, validar_pagos,
)


def precio_topping_adicional(producto):
    return 50 if producto.codigo == 'MC-HELADO-SUAVE' else 0


def identificador_valido(valor):
    return type(valor) is int and 1 <= valor <= 999_999_999


def obtener_pedido(pedido):
    if not isinstance(pedido, (dict, list)) or not 1 <= len(pedido) <= 30:
        raise ValueError
    if isinstance(pedido, dict):
        if any(not clave.isascii() or not clave.isdecimal() or len(clave) > 9 for clave in pedido):
            raise ValueError
        pedido = [{'producto': int(clave), 'cantidad': cantidad} for clave, cantidad in pedido.items()]
    lineas = {}
    for fila in pedido:
        if not isinstance(fila, dict):
            raise ValueError
        producto, cantidad = fila.get('producto'), fila.get('cantidad')
        variante = fila.get('variante')
        toppings, opciones = fila.get('toppings', []), fila.get('opciones', [])
        cantidad_toppings = fila.get('cantidad_toppings', 0)
        if (not identificador_valido(producto) or type(cantidad) is not int or not 1 <= cantidad <= 99
                or (variante is not None and not identificador_valido(variante))
                or type(cantidad_toppings) is not int or not 0 <= cantidad_toppings <= 99
                or not isinstance(toppings, list) or len(toppings) > 4
                or not isinstance(opciones, list) or len(opciones) > 20
                or not all(identificador_valido(clave) for clave in toppings + opciones)
                or len(set(toppings)) != len(toppings) or len(set(opciones)) != len(opciones)):
            raise ValueError
        clave = (producto, variante, tuple(sorted(toppings)), tuple(sorted(opciones)), cantidad_toppings)
        if clave in lineas:
            raise ValueError
        lineas[clave] = cantidad
    return lineas


def receta_para(producto, variante):
    """Ingredientes de la variante (o del producto si la variante no tiene receta) más el empaque de su tamaño."""
    particular = list(variante.receta.all()) if variante else []
    empaque = list(variante.tamano.empaques.all()) if variante and variante.tamano_id else []
    return (particular or list(producto.receta.all())) + empaque


# El SRI no admite facturas a consumidor final por más de 50 USD: desde ese monto se identifica al comprador.
LIMITE_CONSUMIDOR_FINAL = 5000


def exige_receta():
    """Control de inventario. Activado (por defecto), solo se vende lo que tiene receta: cada venta descuenta
    ingredientes y envases y se bloquea si falta stock. Desactivado (modo simple), basta con que el producto,
    su categoría y su variante estén activos: la venta no valida ni descuenta inventario."""
    return Configuracion.objects.filter(pk=1).values_list('exigir_receta', flat=True).first() is not False


def pendientes_control(ctx):
    """Lo que falta para que el control de inventario no deje productos sin poder venderse."""
    productos = Producto.objects.filter(empresa=ctx.empresa, activo=True, familia__activo=True).exclude(
        tipo=TipoProducto.TOPPING).prefetch_related('receta__insumo', 'variantes__receta__insumo', 'variantes__tamano__empaques__insumo')
    sin_receta, usados = [], {}
    for producto in productos:
        for variante in producto.variantes.all():
            if not variante.activo:
                continue
            if not (list(variante.receta.all()) or list(producto.receta.all())):
                sin_receta.append(nombre_linea(producto, variante))
            for ingrediente in receta_para(producto, variante):
                usados[ingrediente.insumo_id] = ingrediente.insumo
    saldos = saldos_local(ctx.local, usados)
    sin_stock = sorted(insumo.nombre for pk, insumo in usados.items() if saldos.get(pk, 0) <= 0)
    return {'sin_receta': sin_receta, 'sin_stock': sin_stock}


def nombre_linea(producto, variante):
    multiples = sum(v.activo for v in producto.variantes.all()) > 1
    return f'{producto.nombre} · {variante.nombre}' if multiples or not variante.principal else producto.nombre


def consumir(receta, cantidad, insumos, consumo):
    for ingrediente in receta:
        insumos[ingrediente.insumo_id] = ingrediente.insumo
        consumo[ingrediente.insumo_id] += ingrediente.cantidad * cantidad


def seleccionar_extras(producto, variante, ids_opciones, ids_toppings, controlar=True):
    grupos = [rel.grupo for rel in producto.grupos_asignados.all()]
    opciones = {op.pk: op for grupo in grupos for op in grupo.opciones.all()
                if op.activo and (not op.producto_extra_id or op.producto_extra.activo)}
    legadas = {op.producto_extra_id: op.pk for op in opciones.values() if op.producto_extra_id}
    if not all(clave in legadas for clave in ids_toppings):
        raise ErrorOperacion('Uno de los toppings ya no está disponible.')
    seleccionados = set(ids_opciones) | {legadas[clave] for clave in ids_toppings}
    if not seleccionados.issubset(opciones):
        raise ErrorOperacion('Una opción ya no está disponible para este producto.')
    extras = []
    sabores = 0
    incluidos = variante.toppings_incluidos if variante and not precio_topping_adicional(producto) else 0
    for grupo in grupos:
        seleccion = [opciones[pk] for pk in sorted(seleccionados) if opciones[pk].grupo_id == grupo.pk]
        n = len(seleccion)
        if not grupo.min_seleccion <= n <= grupo.max_seleccion:
            raise ErrorOperacion(f'Elige entre {grupo.min_seleccion} y {grupo.max_seleccion} opciones de {grupo.nombre}.')
        reparto = grupo.tipo_consumo == 'reparto'
        porcion = variante.porcion_base if variante else Decimal(0)
        if controlar and reparto and n and (porcion <= 0 or any(not op.insumo_id for op in seleccion)):
            raise ErrorOperacion(f'Configura la porción y los ingredientes de {grupo.nombre}.')
        unidades, resto = divmod(int(porcion * 1000), n) if reparto and n else (0, 0)
        if reparto:
            sabores += n
        for indice, op in enumerate(seleccion):
            precio = op.producto_extra.precio_centavos + op.precio_extra if op.producto_extra_id else op.precio_extra
            if not reparto and incluidos:
                precio = 0
                incluidos -= 1
            uso = Decimal(unidades + (indice < resto)) / 1000 if reparto else op.cantidad_consumo
            if not controlar:
                uso = Decimal(0)
            extras.append((op, precio, uso))
    if variante and variante.max_sabores and sabores > variante.max_sabores:
        raise ErrorOperacion('La variante supera la cantidad máxima de sabores.')
    return extras


def toppings_contados(producto, variante, cantidad):
    if not cantidad:
        return []
    precio = precio_topping_adicional(producto)
    if not precio:
        raise ErrorOperacion('Este producto no admite una cantidad de toppings.')
    incluidos = min(cantidad, variante.toppings_incluidos)
    adicionales = cantidad - incluidos
    registro = []
    if incluidos:
        nombre = '1 topping incluido' if incluidos == 1 else f'{incluidos} toppings incluidos'
        registro.append({'nombre': nombre, 'precio': 0})
    if adicionales:
        registro.append({'nombre': 'Topping adicional', 'precio': adicionales * precio, 'cantidad': adicionales})
    return registro


def preparar_lineas(ctx, pedido):
    productos = Producto.objects.filter(empresa=ctx.empresa, activo=True, familia__activo=True).select_related('tarifa').prefetch_related(
        'receta__insumo', 'variantes__receta__insumo', 'variantes__tamano__empaques__insumo',
        'grupos_asignados__grupo__opciones__producto_extra__receta__insumo', 'grupos_asignados__grupo__opciones__insumo',
    ).in_bulk({clave[0] for clave in pedido})
    exigir = exige_receta()
    insumos = {}
    lineas = []
    for (pk, variante_id, toppings, opciones, cantidad_toppings), cantidad in pedido.items():
        producto = productos.get(pk)
        if not producto or producto.tipo == TipoProducto.TOPPING:
            raise ErrorOperacion('El catálogo cambió. Revisa los productos disponibles.')
        disponibles = [v for v in producto.variantes.all() if v.activo]
        variante = next((v for v in disponibles if v.pk == variante_id), None) if variante_id else next((v for v in disponibles if v.principal), None)
        if variante is None:
            raise ErrorOperacion(f'Selecciona una variante disponible de {producto.nombre}.')
        adicionales = toppings_contados(producto, variante, cantidad_toppings)
        extras = seleccionar_extras(producto, variante, opciones, toppings, controlar=exigir)
        consumo = Counter()
        if not exigir:
            # Modo simple: la venta no toca el inventario.
            lineas.append((producto, variante, cantidad, extras, adicionales, consumo))
            continue
        receta = receta_para(producto, variante)
        if not receta:
            raise ErrorOperacion(f'{nombre_linea(producto, variante)} no tiene receta registrada. '
                                 'Configúrala en Gestión → Recetas y medidas para poder venderlo.')
        consumir(receta, cantidad, insumos, consumo)
        extras_detalle = []
        for op, precio, uso in extras:
            receta = list(op.producto_extra.receta.all()) if op.producto_extra_id and op.grupo.tipo_consumo != 'reparto' else []
            if receta:
                consumir(receta, cantidad, insumos, consumo)
                uso = sum(ingrediente.cantidad for ingrediente in receta) if len(receta) == 1 else uso
            elif op.insumo_id and uso:
                insumos[op.insumo_id] = op.insumo
                consumo[op.insumo_id] += uso * cantidad
            extras_detalle.append((op, precio, uso * cantidad))
        lineas.append((producto, variante, cantidad, extras_detalle, adicionales, consumo))
    completo = Counter()
    for *_, consumo in lineas:
        completo.update(consumo)
    saldos = saldos_local(ctx.local, completo)
    faltantes = [insumos[pk].nombre for pk, uso in completo.items() if not insumos[pk].activo or saldos.get(pk, 0) < uso]
    if faltantes:
        raise ErrorOperacion(f'No hay inventario suficiente de {", ".join(sorted(faltantes))} en este local. '
                             'Registra la reposición en Inventario antes de vender.')
    return lineas, insumos


def calcular_importes(lineas, descuento):
    brutos = [cantidad * (variante.precio_centavos + sum(precio for _, precio, _ in extras)
                          + sum(topping['precio'] for topping in toppings))
              for _, variante, cantidad, extras, toppings, _ in lineas]
    total_bruto = sum(brutos)
    if descuento > total_bruto:
        raise ErrorOperacion('El descuento supera el total de los productos.')
    total_0 = total_iva = impuesto = acumulado = asignado = 0
    importes = []
    for linea, bruto in zip(lineas, brutos, strict=True):
        producto = linea[0]
        acumulado += bruto
        nuevo_asignado = redondear(Decimal(descuento * acumulado) / total_bruto) if total_bruto else 0
        rebaja = nuevo_asignado - asignado
        asignado = nuevo_asignado
        neto = bruto - rebaja
        porcentaje = producto.tarifa.porcentaje if producto.tarifa_id else 0
        base = redondear(Decimal(neto) / (1 + Decimal(porcentaje) / 100))
        iva = neto - base
        if porcentaje:
            total_iva += base
        else:
            total_0 += base
        impuesto += iva
        importes.append((rebaja, base, iva))
    return total_bruto - descuento, total_0, total_iva, impuesto, importes


@transaction.atomic
def confirmar_venta(request, token, metodo, pedido, cotizacion, datos, autorizante=None):
    ctx = contexto(request)
    Autorizacion(ctx).exigir('venta.cobrar')
    anterior = Venta.objects.filter(token=token).first()
    if anterior and anterior.empresa_id != ctx.empresa.pk:
        raise ErrorOperacion('La operación pertenece a otra empresa.')
    if anterior and anterior.estado != Venta.Estado.BORRADOR:
        return anterior
    if anterior and anterior.punto_id != ctx.punto.pk:
        raise ErrorOperacion('Retoma el borrador desde el punto que lo registró.')
    sesion = sesion_abierta(ctx.punto)
    if sesion is None:
        raise ErrorOperacion('Abre una sesión de caja para cobrar.')
    if sesion.fecha_operativa != timezone.localdate():
        raise ErrorOperacion('Cierra el turno del día anterior en Finanzas y abre el de hoy para cobrar.')
    lineas, insumos = preparar_lineas(ctx, pedido)
    descuento, propina = datos.get('descuento', 0), datos.get('propina', 0)
    if any(type(valor) is not int or not 0 <= valor <= 999999999 for valor in (descuento, propina)):
        raise ValueError('Revisa el descuento y la propina.')
    neto, subtotal_0, subtotal_iva, iva, importes = calcular_importes(lineas, descuento)
    config = Configuracion.objects.filter(pk=1).first() or Configuracion()
    bruto = neto + descuento
    autoriza_descuento = None
    if descuento and descuento * 100 > bruto * config.descuento_maximo:
        autoriza_descuento = Autorizacion(ctx, autorizante).exigir(
            'venta.descuento_alto', motivo=f'Un descuento mayor al {config.descuento_maximo} % requiere la autorización de Administración.')
    total = neto + propina
    if cotizacion is not None and cotizacion != total:
        raise ErrorOperacion('El precio cambió. Revisa el total y vuelve a cobrar.')
    comprador = validar_comprador(datos.get('comprador'))
    if comprador is None and total > LIMITE_CONSUMIDOR_FINAL:
        raise ErrorOperacion('Las ventas de más de $50,00 no se pueden facturar a consumidor final. '
                             'Ingresa la cédula o el RUC y el nombre del cliente.')
    pagos, recibido, cambio = validar_pagos(datos.get('pagos'), metodo, total, datos.get('recibido') if datos.get('pagos') or metodo == MetodoPago.EFECTIVO else None)
    cliente, identidad = guardar_cliente(ctx.empresa, comprador)
    venta = anterior or Venta(token=token)
    datos_venta = {'metodo_pago': pagos[0][0].codigo, 'total_centavos': total, 'recibido_centavos': recibido,
                   'cambio_registrado': cambio, 'empresa': ctx.empresa, 'punto': ctx.punto, 'sesion': sesion,
                   'operador': ctx.operador, 'cliente': cliente, 'comprador': identidad, 'subtotal_0': subtotal_0,
                   'subtotal_iva': subtotal_iva, 'iva': iva, 'descuento': descuento, 'propina': propina,
                   'estado': Venta.Estado.EMITIDA, 'pedido_borrador': []}
    for campo, valor in datos_venta.items():
        setattr(venta, campo, valor)
    if anterior:
        venta.fecha = timezone.now()
    venta.save()
    for (producto, variante, cantidad, extras, toppings, consumo), (rebaja, base, impuesto) in zip(lineas, importes, strict=True):
        mostrar_presentacion = not variante.principal or sum(v.activo for v in producto.variantes.all()) > 1
        nombre = f'{producto.nombre} · {variante.nombre}'[:80] if mostrar_presentacion else producto.nombre
        detalle = Detalle.objects.create(venta=venta, producto=producto, variante=variante, nombre=nombre,
                                         cantidad=cantidad, codigo=producto.codigo, tarifa=producto.tarifa,
                                         precio_centavos=variante.precio_centavos, descuento=rebaja,
                                         base_imponible=base, valor_iva=impuesto,
                                         toppings=[{'nombre': op.nombre, 'precio': precio} for op, precio, _ in extras] + toppings)
        DetalleOpcion.objects.bulk_create([DetalleOpcion(detalle=detalle, opcion=op, nombre=op.nombre,
                                                precio_extra=precio, cantidad_consumida=uso) for op, precio, uso in extras])
        for pk, uso in consumo.items():
            mover_stock(ctx, insumos[pk], -uso, TipoMovimiento.VENTA, venta=venta, detalle=detalle)
    registrar_pagos(venta, pagos)
    Factura.objects.create(venta=venta, negocio=str(ctx.empresa), terminal=ctx.punto.descripcion,
                           aviso_privacidad=config.aviso_privacidad if comprador else '')
    if autoriza_descuento is not None:
        porcentaje = round(descuento * 100 / bruto, 1) if bruto else 0
        auditar('venta.descuento', f'Descuento de {porcentaje} % en la venta #{venta.pk:06d} (límite {config.descuento_maximo} %).',
                ctx, autorizado_por=autoriza_descuento, venta=venta.pk, descuento=descuento, bruto=bruto)
    if settings.HELADERIA_CAJA_SRI_PRUEBAS:
        from .facturacion_caja import preparar_comprobante_caja

        preparar_comprobante_caja(venta)
    else:
        emitir(venta)
    return venta
