"""Servicios SOAP de recepción y autorización para certificación del SRI."""

from base64 import b64encode
from dataclasses import dataclass
from http.client import HTTPException, HTTPSConnection
import re

from lxml import etree

from .factura_sri import AMBIENTE_PRUEBAS, CODIGO_FACTURA


HOST_PRUEBAS = 'celcer.sri.gob.ec'
SOAP = 'http://schemas.xmlsoap.org/soap/envelope/'
RECEPCION = 'http://ec.gob.sri.ws.recepcion'
AUTORIZACION = 'http://ec.gob.sri.ws.autorizacion'
LIMITE_RESPUESTA = 2 * 1024 * 1024


class ErrorServicioSRI(ValueError):
    pass


@dataclass(frozen=True)
class ResultadoSRI:
    estado: str
    mensajes: tuple[str, ...] = ()
    numero: str = ''
    fecha: str = ''
    registrada: bool = False


def leer_xml(datos):
    try:
        raiz = etree.fromstring(datos, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    except etree.XMLSyntaxError as exc:
        raise ErrorServicioSRI('El XML recibido no es válido.') from exc
    if raiz.getroottree().docinfo.doctype:
        raise ErrorServicioSRI('El XML no debe declarar un DTD.')
    return raiz


def validar_clave_pruebas(clave):
    if not re.fullmatch(r'[0-9]{49}', clave) or clave[8:10] != CODIGO_FACTURA or clave[23] != AMBIENTE_PRUEBAS:
        raise ErrorServicioSRI('Indica una clave de acceso de 49 dígitos para una factura de pruebas.')


def llamar(espacio, servicio, operacion, parametro, valor, etiqueta_respuesta):
    sobre = etree.Element(f'{{{SOAP}}}Envelope', nsmap={'soap': SOAP})
    cuerpo = etree.SubElement(sobre, f'{{{SOAP}}}Body')
    llamada = etree.SubElement(cuerpo, f'{{{espacio}}}{operacion}', nsmap={'sri': espacio})
    etree.SubElement(llamada, parametro).text = valor
    conexion = HTTPSConnection(HOST_PRUEBAS, timeout=12)
    try:
        conexion.request('POST', f'/comprobantes-electronicos-ws/{servicio}',
                         body=etree.tostring(sobre, encoding='UTF-8', xml_declaration=True),
                         headers={'Content-Type': 'text/xml; charset=utf-8', 'SOAPAction': '""'})
        respuesta = conexion.getresponse()
        datos = respuesta.read(LIMITE_RESPUESTA + 1)
    except (OSError, HTTPException) as exc:
        raise ErrorServicioSRI(f'No se pudo completar la conexión con {servicio}.') from exc
    finally:
        conexion.close()

    if len(datos) > LIMITE_RESPUESTA:
        raise ErrorServicioSRI('La respuesta del SRI superó el tamaño admitido.')
    if respuesta.status != 200:
        raise ErrorServicioSRI(f'El SRI respondió HTTP {respuesta.status} en {servicio}.')
    raiz = leer_xml(datos)
    resultado = raiz.find(f'{{{SOAP}}}Body/{{{espacio}}}{operacion}Response/{etiqueta_respuesta}')
    if resultado is None:
        raise ErrorServicioSRI(f'El SRI devolvió una respuesta SOAP inesperada en {servicio}.')
    return resultado


def mensajes_sri(nodos):
    return tuple(
        ' | '.join(texto for campo in ('identificador', 'mensaje', 'informacionAdicional')
                   if (texto := nodo.findtext(campo, '').strip()))
        for nodo in nodos
    )


def enviar_factura(xml_firmado):
    raiz = leer_xml(xml_firmado)
    if (raiz.tag != 'factura' or raiz.findtext('infoTributaria/ambiente') != AMBIENTE_PRUEBAS
            or raiz.find('{http://www.w3.org/2000/09/xmldsig#}Signature') is None):
        raise ErrorServicioSRI('El envío requiere una factura de pruebas firmada.')
    validar_clave_pruebas(raiz.findtext('infoTributaria/claveAcceso', ''))
    resultado = llamar(RECEPCION, 'RecepcionComprobantesOffline', 'validarComprobante',
                       'xml', b64encode(xml_firmado).decode('ascii'), 'RespuestaRecepcionComprobante')
    estado = resultado.findtext('estado', '').strip()
    if estado not in ('RECIBIDA', 'DEVUELTA'):
        raise ErrorServicioSRI('El SRI devolvió un estado de recepción desconocido.')
    return ResultadoSRI(estado, mensajes_sri(resultado.findall('./comprobantes/comprobante/mensajes/mensaje')))


def consultar_factura(clave):
    validar_clave_pruebas(clave)
    resultado = llamar(AUTORIZACION, 'AutorizacionComprobantesOffline', 'autorizacionComprobante',
                       'claveAccesoComprobante', clave, 'RespuestaAutorizacionComprobante')
    if resultado.findtext('claveAccesoConsultada', '').strip() != clave:
        raise ErrorServicioSRI('El SRI no devolvió la clave de acceso consultada.')
    autorizaciones = resultado.findall('autorizaciones/autorizacion')
    if not autorizaciones:
        if resultado.findtext('numeroComprobantes', '').strip() != '0':
            raise ErrorServicioSRI('El SRI devolvió una respuesta de autorización incompleta.')
        return ResultadoSRI('PENDIENTE')
    autorizada = next((nodo for nodo in autorizaciones if nodo.findtext('estado') == 'AUTORIZADO'), None)
    if autorizada is not None:
        numero = autorizada.findtext('numeroAutorizacion', '').strip()
        fecha = autorizada.findtext('fechaAutorizacion', '').strip()
        if autorizada.findtext('ambiente', '').strip() != 'PRUEBAS' or numero != clave or not fecha:
            raise ErrorServicioSRI('La autorización recibida no coincide con la factura de pruebas.')
        return ResultadoSRI('AUTORIZADO', mensajes_sri(autorizada.findall('mensajes/mensaje')), numero, fecha)
    mensajes = mensajes_sri(nodo for autorizacion in autorizaciones for nodo in autorizacion.findall('mensajes/mensaje'))
    estados = {nodo.findtext('estado', '').strip() for nodo in autorizaciones}
    if estados & {'EN PROCESAMIENTO', 'EN PROCESO', 'PPR'}:
        return ResultadoSRI('PENDIENTE', mensajes, registrada=True)
    if estados <= {'NO AUTORIZADO', 'RECHAZADO'}:
        return ResultadoSRI('NO AUTORIZADO', mensajes)
    raise ErrorServicioSRI('El SRI devolvió un estado de autorización desconocido.')
