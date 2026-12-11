from decimal import Decimal
import re
import unicodedata
from secrets import randbelow

from lxml import etree


AMBIENTE_PRUEBAS = '1'
EMISION_NORMAL = '1'
CODIGO_FACTURA = '01'
LEYENDA_RIMPE = 'CONTRIBUYENTE NEGOCIO POPULAR - RÉGIMEN RIMPE'
XSD = 'http://www.w3.org/2001/XMLSchema'


class ErrorFacturaSRI(ValueError):
    pass


def cargar_esquema_factura(ruta):
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    esquema = etree.parse(str(ruta), parser=parser)
    patron = esquema.find(
        "./xs:simpleType[@name='contribuyenteRimpe']/xs:restriction/xs:pattern", namespaces={'xs': XSD},
    )
    # El XSD anterior solo admite la leyenda general. El anexo 22 del SRI exige esta otra para Negocio Popular.
    if patron is not None and patron.get('value') == 'CONTRIBUYENTE RÉGIMEN RIMPE':
        patron.set('value', f'CONTRIBUYENTE RÉGIMEN RIMPE|{LEYENDA_RIMPE}')
    return etree.XMLSchema(esquema)


def clave_acceso(punto, fecha, secuencial, codigo_numerico):
    ruc = punto.local.empresa.ruc or ''
    if not re.fullmatch(r'[0-9]{13}', ruc):
        raise ErrorFacturaSRI('El emisor necesita un RUC de 13 cifras.')
    if any(not re.fullmatch(r'[0-9]{3}', codigo) for codigo in (punto.local.codigo, punto.codigo)):
        raise ErrorFacturaSRI('El establecimiento y el punto de emisión necesitan códigos de 3 cifras.')
    if not 1 <= secuencial <= 999_999_999 or not 0 <= codigo_numerico <= 99_999_999:
        raise ErrorFacturaSRI('Revisa el secuencial y el código numérico del comprobante.')
    clave = (f'{fecha:%d%m%Y}{CODIGO_FACTURA}{ruc}{AMBIENTE_PRUEBAS}{punto.local.codigo}{punto.codigo}'
             f'{secuencial:09d}{codigo_numerico:08d}{EMISION_NORMAL}')
    suma = sum(int(digito) * (2 + indice % 6) for indice, digito in enumerate(reversed(clave)))
    digito = 11 - suma % 11
    return f'{clave}{0 if digito == 11 else 1 if digito == 10 else digito}'


def importe(centavos):
    return f'{Decimal(centavos) / 100:.2f}'


def campos(nodo, **valores):
    for nombre, valor in valores.items():
        etree.SubElement(nodo, nombre).text = str(valor)


def iva_cero(nodo, base):
    campos(nodo, codigo=2, codigoPorcentaje=0, baseImponible=importe(base), valor='0.00')


def una_linea(texto, limite):
    return ' '.join(texto.split())[:limite]  # El esquema del SRI no admite saltos de línea.


def descripcion_detalle(detalle):
    """Nombre del producto con sus opciones sin costo (por ejemplo, el sabor). Las adiciones pagadas van en su propia línea."""
    gratis = [extra['nombre'] for extra in detalle.toppings if extra.get('nombre') and not extra.get('precio')]
    return una_linea(f"{detalle.nombre} + {', '.join(gratis)}" if gratis else detalle.nombre, 300)


def codigo_adicion(nombre):
    simple = unicodedata.normalize('NFKD', nombre).encode('ascii', 'ignore').decode().upper()
    return ('ADI-' + re.sub(r'[^A-Z0-9]+', '-', simple).strip('-'))[:25]


def lineas_factura(detalle):
    """Divide un detalle en el producto y una línea por cada adición pagada, repartiendo su descuento.

    Devuelve (código, descripción, cantidad, precio unitario, descuento, base) en centavos; las bases suman la del detalle.
    """
    partes = [(detalle.codigo, descripcion_detalle(detalle), detalle.cantidad, detalle.precio_centavos)]
    for extra in detalle.toppings:
        if extra.get('precio'):
            unidades = extra.get('cantidad', 1)
            partes.append((codigo_adicion(extra['nombre']), una_linea(f"Adición {extra['nombre']}", 300),
                           detalle.cantidad * unidades, extra['precio'] // unidades))
    brutos = [cantidad * precio for _, _, cantidad, precio in partes]
    total = sum(brutos)
    lineas, asignado, acumulado = [], 0, 0
    for (codigo, descripcion, cantidad, precio), bruto in zip(partes, brutos, strict=True):
        acumulado += bruto
        nuevo = detalle.descuento * acumulado // total if total else 0
        descuento, asignado = nuevo - asignado, nuevo
        lineas.append((codigo, descripcion, cantidad, precio, descuento, bruto - descuento))
    return lineas


def generar_factura_pruebas(venta, detalles, pagos, *, fecha, secuencial, codigo_numerico=None):
    """Construye una factura de pruebas para el emisor RIMPE Negocio Popular con IVA 0 %."""
    punto = venta.punto
    local, empresa = punto.local, punto.local.empresa
    if empresa.regimen.casefold() != 'rimpe - negocio popular'.casefold():
        raise ErrorFacturaSRI('Esta prueba usa la configuración de RIMPE Negocio Popular.')
    if not empresa.razon_social or not empresa.direccion_matriz or not local.direccion:
        raise ErrorFacturaSRI('Completa la razón social y las direcciones de matriz y establecimiento.')

    detalles, pagos = tuple(detalles), tuple(pagos)
    if not detalles or not pagos:
        raise ErrorFacturaSRI('La factura necesita detalles de venta y al menos un pago.')
    if venta.iva or venta.subtotal_iva or any(detalle.valor_iva for detalle in detalles):
        raise ErrorFacturaSRI('Los productos de esta prueba deben tener IVA 0 %.')
    base = sum(detalle.base_imponible for detalle in detalles)
    descuento = sum(detalle.descuento for detalle in detalles)
    if (base != venta.subtotal_0 or descuento != venta.descuento or base + venta.propina != venta.total_centavos
            or sum(pago.valor for pago in pagos) != venta.total_centavos):
        raise ErrorFacturaSRI('Los subtotales o pagos no coinciden con el total de la venta.')
    comprador = venta.comprador
    if not all(comprador.get(campo) for campo in ('tipo', 'nombre', 'identificacion')):
        raise ErrorFacturaSRI('Completa la identificación y el nombre del comprador.')
    if any(not re.fullmatch(r'[0-9]{2}', pago.forma.codigo_sri) for pago in pagos):
        raise ErrorFacturaSRI('Configura el código SRI de cada forma de pago.')

    codigo_numerico = randbelow(100_000_000) if codigo_numerico is None else codigo_numerico
    clave = clave_acceso(punto, fecha, secuencial, codigo_numerico)
    xml = etree.Element('factura', id='comprobante', version='2.1.0')
    tributaria = etree.SubElement(xml, 'infoTributaria')
    campos(tributaria, ambiente=AMBIENTE_PRUEBAS, tipoEmision=EMISION_NORMAL, razonSocial=empresa.razon_social)
    if empresa.nombre_comercial:
        campos(tributaria, nombreComercial=empresa.nombre_comercial)
    campos(tributaria, ruc=empresa.ruc, claveAcceso=clave, codDoc=CODIGO_FACTURA, estab=local.codigo,
           ptoEmi=punto.codigo, secuencial=f'{secuencial:09d}', dirMatriz=empresa.direccion_matriz)
    if empresa.agente_retencion:
        campos(tributaria, agenteRetencion=empresa.agente_retencion)
    campos(tributaria, contribuyenteRimpe=LEYENDA_RIMPE)

    info = etree.SubElement(xml, 'infoFactura')
    campos(info, fechaEmision=f'{fecha:%d/%m/%Y}', dirEstablecimiento=local.direccion)
    if empresa.contribuyente_especial:
        campos(info, contribuyenteEspecial=empresa.contribuyente_especial)
    campos(info, obligadoContabilidad='SI' if empresa.obligado_contabilidad else 'NO',
           tipoIdentificacionComprador=comprador['tipo'], razonSocialComprador=comprador['nombre'],
           identificacionComprador=comprador['identificacion'])
    if comprador.get('direccion'):
        campos(info, direccionComprador=comprador['direccion'])
    campos(info, totalSinImpuestos=importe(base), totalDescuento=importe(descuento))
    impuestos = etree.SubElement(info, 'totalConImpuestos')
    iva_cero(etree.SubElement(impuestos, 'totalImpuesto'), base)
    campos(info, propina=importe(venta.propina), importeTotal=importe(venta.total_centavos), moneda='DOLAR')
    nodos_pago = etree.SubElement(info, 'pagos')
    for pago in pagos:
        campos(etree.SubElement(nodos_pago, 'pago'), formaPago=pago.forma.codigo_sri, total=importe(pago.valor))

    nodos_detalle = etree.SubElement(xml, 'detalles')
    for detalle in detalles:
        if not detalle.codigo or detalle.cantidad <= 0 or detalle.importe_centavos - detalle.descuento != detalle.base_imponible:
            raise ErrorFacturaSRI('Revisa el código, cantidad e importe de los productos.')
        for codigo, descripcion, cantidad, precio, descuento_linea, base_linea in lineas_factura(detalle):
            nodo = etree.SubElement(nodos_detalle, 'detalle')
            campos(nodo, codigoPrincipal=codigo, descripcion=descripcion, cantidad=cantidad,
                   precioUnitario=importe(precio), descuento=importe(descuento_linea),
                   precioTotalSinImpuesto=importe(base_linea))
            impuestos = etree.SubElement(nodo, 'impuestos')
            impuesto = etree.SubElement(impuestos, 'impuesto')
            campos(impuesto, codigo=2, codigoPorcentaje=0, tarifa='0.00', baseImponible=importe(base_linea), valor='0.00')
    return xml
