"""Emisión en certificación de la factura asociada a un cobro de la caja de pruebas."""

from datetime import timedelta

from django.db import transaction
from django.db.models import F
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from lxml import etree

from .factura_sri import ErrorFacturaSRI, cargar_esquema_factura, generar_factura_pruebas
from .models import PRIMER_SECUENCIAL_CAJA_SRI, ComprobanteElectronico, PuntoEmision
from .pruebas_sri import ESQUEMA_FACTURA, firmar_factura
from .servicio_sri import ErrorServicioSRI, consultar_factura, enviar_factura, leer_xml


def preparar_comprobante_caja(venta):
    from .firma_automatica import despertar_cola, firma_activa

    punto = PuntoEmision.objects.select_for_update().select_related('local__empresa').get(pk=venta.punto_id)
    secuencial = max(PRIMER_SECUENCIAL_CAJA_SRI, punto.secuencial_factura + 1)
    fecha = timezone.localdate(venta.fecha)
    factura = generar_factura_pruebas(venta, venta.detalles.order_by('pk'), venta.pagos.select_related('forma'),
                                      fecha=fecha, secuencial=secuencial)
    try:
        cargar_esquema_factura(ESQUEMA_FACTURA).assertValid(factura)
    except etree.DocumentInvalid as exc:
        raise ErrorFacturaSRI(f'No se pudo generar la factura de prueba: {exc}') from exc
    automatico = firma_activa(venta.empresa_id, punto.local.empresa.ruc) is not None
    comprobante = ComprobanteElectronico.objects.create(
        venta=venta, punto=punto, tipo=ComprobanteElectronico.Tipo.FACTURA, secuencial=secuencial,
        fecha_emision=fecha, clave_acceso=factura.findtext('infoTributaria/claveAcceso'),
        valor_total=venta.total_centavos, estado_sri=ComprobanteElectronico.PENDIENTE,
        xml_demo=etree.tostring(factura, encoding='unicode'), sri_caja_pruebas=True,
        sri_automatico=automatico,
    )
    punto.secuencial_factura = secuencial
    punto.save(update_fields=['secuencial_factura'])
    if automatico:
        transaction.on_commit(despertar_cola)
    return comprobante


@transaction.atomic
def reservar_comprobante(pk, transmitir, firma):
    comprobante = ComprobanteElectronico.objects.select_for_update().get(pk=pk, sri_caja_pruebas=True)
    ahora = timezone.now()
    if comprobante.estado_sri == ComprobanteElectronico.AUTORIZADO:
        return comprobante, None
    if comprobante.sri_reserva_hasta and comprobante.sri_reserva_hasta > ahora:
        raise ErrorFacturaSRI('Hay una operación en curso para esta factura. Vuelve a consultarla en unos segundos.')
    if not comprobante.sri_firmado:
        if not transmitir or firma is None:
            raise ErrorFacturaSRI('Firma y envía la factura antes de consultar su autorización.')
        xml = leer_xml(comprobante.xml_demo.encode())
        comprobante.xml_demo = firmar_factura(xml, cargar_esquema_factura(ESQUEMA_FACTURA), *firma).decode()
        comprobante.sri_firmado = True
    reserva = ahora + timedelta(seconds=60)
    comprobante.sri_reserva_hasta = reserva
    comprobante.save(update_fields=['xml_demo', 'sri_firmado', 'sri_reserva_hasta'])
    return comprobante, reserva


def procesar_comprobante(pk, *, transmitir=False, firma=None):
    comprobante, reserva = reservar_comprobante(pk, transmitir, firma)
    if reserva is None:
        return
    estado = comprobante.estado_sri
    cambios = {'sri_reserva_hasta': None}
    try:
        primer_envio = not comprobante.intentos and estado == ComprobanteElectronico.PENDIENTE
        if not transmitir or not primer_envio:
            resultado = consultar_factura(comprobante.clave_acceso)
        if (transmitir and estado == ComprobanteElectronico.PENDIENTE
                and (primer_envio or (resultado.estado == 'PENDIENTE' and not resultado.registrada))):
            reservado = ComprobanteElectronico.objects.filter(pk=pk, sri_reserva_hasta=reserva)
            if not reservado.update(intentos=F('intentos') + 1):
                return
            resultado = enviar_factura(comprobante.xml_demo.encode())
        cambios['mensajes_sri'] = '\n'.join(resultado.mensajes)
        if resultado.estado == 'AUTORIZADO':
            try:
                fecha = parse_datetime(resultado.fecha)
            except ValueError as exc:
                raise ErrorServicioSRI('El SRI respondió con una fecha de autorización inválida.') from exc
            if fecha is None or timezone.is_naive(fecha):
                raise ErrorServicioSRI('El SRI respondió con una fecha de autorización inválida.')
            cambios.update(estado_sri=ComprobanteElectronico.AUTORIZADO, numero_autorizacion=resultado.numero,
                           fecha_autorizacion=fecha)
        elif (resultado.estado == 'RECIBIDA' or resultado.registrada
              or (resultado.estado == 'DEVUELTA'
                  and any(mensaje.split(' | ', 1)[0] in {'43', '70'} for mensaje in resultado.mensajes))):
            cambios['estado_sri'] = ComprobanteElectronico.RECIBIDO
        elif resultado.estado in {'DEVUELTA', 'NO AUTORIZADO'}:
            cambios['estado_sri'] = ComprobanteElectronico.RECHAZADO
        elif not cambios['mensajes_sri']:
            cambios['mensajes_sri'] = 'El SRI todavía no devuelve una autorización para esta clave.'
    except ErrorServicioSRI as exc:
        cambios['mensajes_sri'] = str(exc)
    finally:
        if comprobante.sri_automatico:
            nuevo_estado = cambios.get('estado_sri', estado)
            if nuevo_estado in (ComprobanteElectronico.PENDIENTE, ComprobanteElectronico.RECIBIDO):
                segundos = 5 if estado != nuevo_estado else 30
                cambios['sri_proximo_intento'] = timezone.now() + timedelta(seconds=segundos)
            else:
                cambios['sri_proximo_intento'] = None
        ComprobanteElectronico.objects.filter(pk=pk, sri_reserva_hasta=reserva).update(**cambios)
