"""Contenido compartido por la vista y el RIDE descargable de una factura."""

from .servicio_sri import leer_xml


FORMAS_PAGO_RIDE = {
    '01': 'Sin utilización del sistema financiero (efectivo)',
    '16': 'Tarjeta de débito',
    '19': 'Tarjeta de crédito',
    '20': 'Otros con utilización del sistema financiero',
}


def etiqueta_pago_ride(codigo):
    return f'{codigo} – {FORMAS_PAGO_RIDE.get(codigo, "Código SRI")}'


def desglose_totales_ride(datos):
    desglose = [('Subtotal sin impuestos', datos['totalSinImpuestos']), ('Descuento', datos['totalDescuento'])]
    for codigo, base, impuesto in datos['impuestos']:
        tarifa = '0 %' if codigo == '0' else f'código {codigo}'
        desglose.extend([(f'Base imponible de IVA ({tarifa})', base), (f'IVA aplicado ({tarifa})', impuesto)])
    if datos['propina'] not in ('', '0.00'):
        desglose.append(('Propina', datos['propina']))
    return desglose


def direccion_legible(original, configurada):
    # Solo restaura diacríticos si la dirección coincide exactamente al perder sus caracteres no ASCII.
    if '?' in original and configurada.encode('ascii', 'replace').decode('ascii') == original:
        return configurada
    return original


def contenido_ride(comprobante):
    factura = leer_xml(comprobante.xml_demo.encode())
    tributaria = factura.find('infoTributaria')
    datos = {campo: tributaria.findtext(campo, '') for campo in
             ('ruc', 'razonSocial', 'nombreComercial', 'dirMatriz', 'contribuyenteRimpe', 'agenteRetencion',
              'estab', 'ptoEmi', 'secuencial', 'tipoEmision')}
    info = factura.find('infoFactura')
    for campo in ('dirEstablecimiento', 'obligadoContabilidad', 'fechaEmision', 'tipoIdentificacionComprador',
                  'razonSocialComprador', 'identificacionComprador', 'direccionComprador', 'contribuyenteEspecial',
                  'totalSinImpuestos', 'totalDescuento', 'propina', 'importeTotal'):
        datos[campo] = info.findtext(campo, '')
    datos['dirMatriz'] = direccion_legible(datos['dirMatriz'], comprobante.punto.local.empresa.direccion_matriz)
    datos['dirEstablecimiento'] = direccion_legible(datos['dirEstablecimiento'], comprobante.punto.local.direccion)
    datos['numero'] = '-'.join(datos[campo] for campo in ('estab', 'ptoEmi', 'secuencial'))
    datos['detalles'] = [
        tuple(detalle.findtext(campo, '') for campo in
              ('codigoPrincipal', 'descripcion', 'cantidad', 'precioUnitario', 'descuento', 'precioTotalSinImpuesto'))
        for detalle in factura.findall('detalles/detalle')
    ]
    datos['pagos'] = [(pago.findtext('formaPago', ''), pago.findtext('total', ''))
                      for pago in info.findall('pagos/pago')]
    datos['impuestos'] = [(impuesto.findtext('codigoPorcentaje', ''), impuesto.findtext('baseImponible', ''),
                           impuesto.findtext('valor', '')) for impuesto in info.findall('totalConImpuestos/totalImpuesto')]
    return datos
