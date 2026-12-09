"""Factura de certificación y su historial local, compartidos por la web y la consola."""

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from django.conf import settings
from django.utils import timezone
from lxml import etree

from .factura_sri import ErrorFacturaSRI, cargar_esquema_factura, generar_factura_pruebas
from .models import Detalle, FormaPago, MetodoPago, Pago, Venta
from .servicio_sri import ResultadoSRI, leer_xml, validar_clave_pruebas


ESQUEMA_FACTURA = Path(__file__).with_name('esquemas_sri') / 'factura_V2.1.0.xsd'
SUFIJOS_RESULTADO = {
    'AUTORIZADO': '.autorizado.json',
    'NO AUTORIZADO': '.no-autorizado.json',
    'RECIBIDA': '.recepcion.json',
    'DEVUELTA': '.recepcion.json',
}


def preparar_factura(punto, secuencial, xsd=ESQUEMA_FACTURA):
    forma = FormaPago.objects.filter(codigo=MetodoPago.EFECTIVO, activa=True, codigo_sri='01').first()
    if forma is None:
        raise ErrorFacturaSRI('Configura Efectivo con el código SRI 01 para esta prueba.')
    total = 100
    venta = Venta(punto=punto, subtotal_0=total, total_centavos=total,
                  comprador={'tipo': '07', 'nombre': 'CONSUMIDOR FINAL', 'identificacion': '9999999999999'})
    detalle = Detalle(codigo='PRUEBA', nombre='Producto de prueba', cantidad=1,
                      precio_centavos=total, base_imponible=total)
    factura = generar_factura_pruebas(venta, [detalle], [Pago(forma=forma, valor=total)],
                                      fecha=timezone.localdate(), secuencial=secuencial)
    try:
        esquema = cargar_esquema_factura(xsd)
        esquema.assertValid(factura)
    except (OSError, etree.LxmlError) as exc:
        raise ErrorFacturaSRI(f'No se pudo validar la factura con el XSD: {exc}') from exc
    return factura, esquema


def firmar_factura(factura, esquema, privada, certificado):
    from .firma_sri import firmar_xml

    xml = firmar_xml(factura, privada, certificado)
    try:
        esquema.assertValid(leer_xml(xml))
    except etree.DocumentInvalid as exc:
        raise ErrorFacturaSRI(f'La factura firmada no cumple el XSD: {exc}') from exc
    return xml


def prefijo_punto(punto):
    prefijo = f'{punto.local.empresa.ruc or ""}-{punto.local.codigo}-{punto.codigo}'
    if not re.fullmatch(r'[0-9]{13}-[0-9]{3}-[0-9]{3}', prefijo):
        raise ErrorFacturaSRI('Completa el RUC de 13 dígitos y los códigos de establecimiento y punto de emisión.')
    return prefijo


def directorio_pruebas():
    return settings.BASE_DIR / '.sri-pruebas'


def comprobantes_prueba(punto):
    prefijo = prefijo_punto(punto)
    patron = re.compile(rf'{prefijo}-[0-9]{{9}}\.xml')
    archivos = sorted(directorio_pruebas().glob(f'{prefijo}-*.xml'), reverse=True)
    return [ComprobantePrueba(archivo) for archivo in archivos if patron.fullmatch(archivo.name) and archivo.is_file()]


def comprobante_prueba(punto, secuencial):
    if not 1 <= secuencial <= 999_999_999:
        raise ErrorFacturaSRI('El secuencial de pruebas debe estar entre 1 y 999999999.')
    return ComprobantePrueba(directorio_pruebas() / f'{prefijo_punto(punto)}-{secuencial:09d}.xml')


@dataclass(frozen=True)
class ComprobantePrueba:
    archivo: Path

    @property
    def secuencial(self):
        return self.archivo.stem.rsplit('-', 1)[1]

    def clave_acceso(self):
        xml = leer_xml(self.archivo.read_bytes())
        clave = xml.findtext('infoTributaria/claveAcceso', '')
        validar_clave_pruebas(clave)
        if clave[10:23] + clave[24:39] != self.archivo.stem.replace('-', ''):
            raise ErrorFacturaSRI('La clave del XML no corresponde al comprobante de este punto de emisión.')
        return clave

    def guardar(self, xml):
        self.archivo.parent.mkdir(exist_ok=True)
        # Reservar antes de enviar impide emitir dos veces si se repite una petición.
        try:
            with self.archivo.open('xb') as salida:
                salida.write(xml)
        except FileExistsError as exc:
            raise ErrorFacturaSRI('Ese secuencial ya tiene una factura guardada. Consulta su autorización.') from exc

    def guardar_resultado(self, resultado):
        sufijo = SUFIJOS_RESULTADO.get(resultado.estado)
        if sufijo is None:
            return
        # Una respuesta de recepción o un rechazo tardío no desplaza una autorización guardada.
        destino = self.archivo.with_suffix(sufijo)
        temporal = None
        try:
            with NamedTemporaryFile('w', encoding='utf-8', dir=destino.parent, delete=False) as salida:
                temporal = Path(salida.name)
                json.dump(asdict(resultado), salida, ensure_ascii=False)
            temporal.replace(destino)
        finally:
            if temporal is not None:
                temporal.unlink(missing_ok=True)

    def resultado(self):
        for sufijo in dict.fromkeys(SUFIJOS_RESULTADO.values()):
            try:
                datos = json.loads(self.archivo.with_suffix(sufijo).read_text(encoding='utf-8'))
                return ResultadoSRI(**datos)
            except FileNotFoundError:
                continue
        return ResultadoSRI('SIN CONSULTAR')
