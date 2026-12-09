import os
import sys
from getpass import getpass
from pathlib import Path
from time import sleep

from django.core.management.base import BaseCommand, CommandError

from caja.models import PRIMER_SECUENCIAL_CAJA_SRI, PuntoEmision


class Command(BaseCommand):
    help = 'Prepara una factura ficticia y permite enviarla al ambiente de pruebas del SRI.'

    def add_arguments(self, parser):
        modo = parser.add_mutually_exclusive_group()
        modo.add_argument('--enviar', action='store_true', help='Firma y envía una factura nueva a certificación.')
        modo.add_argument('--consultar', metavar='CLAVE', help='Consulta la autorización de una factura de pruebas.')
        parser.add_argument('--punto', type=int, help='ID del punto de emisión si hay más de uno activo.')
        parser.add_argument('--secuencial', type=int, default=1, help='Secuencial de pruebas. Por defecto, 1.')
        parser.add_argument('--certificado', default=os.environ.get('HELADERIA_FIRMA_P12'),
                            help='Ruta al certificado PKCS#12.')
        parser.add_argument('--xsd', type=Path, help='Usa otro XSD de factura 2.1.0 en lugar de la copia incluida.')

    def handle(self, *args, enviar, consultar, punto, secuencial, certificado, xsd, **options):
        try:
            from caja.factura_sri import ErrorFacturaSRI
            from caja.pruebas_sri import ESQUEMA_FACTURA, comprobante_prueba, firmar_factura, preparar_factura
            from caja.servicio_sri import ErrorServicioSRI, consultar_factura, enviar_factura
        except ImportError as exc:
            raise CommandError('Instala las dependencias de requirements-firma-sri.txt.') from exc

        if consultar is not None:
            try:
                resultado = consultar_factura(consultar)
            except ErrorServicioSRI as exc:
                raise CommandError(str(exc)) from exc
            self.mostrar_autorizacion(resultado, consultar)
            return

        if enviar and not certificado:
            raise CommandError('Indica --certificado o configura HELADERIA_FIRMA_P12.')
        if not 1 <= secuencial < PRIMER_SECUENCIAL_CAJA_SRI:
            raise CommandError(f'El secuencial de una factura ficticia debe estar entre 1 y {PRIMER_SECUENCIAL_CAJA_SRI - 1}.')
        puntos_activos = PuntoEmision.objects.select_related('local__empresa').filter(activo=True, local__activo=True)
        if punto is not None:
            puntos_activos = puntos_activos.filter(pk=punto)
        puntos = list(puntos_activos.order_by('pk')[:2])
        if len(puntos) != 1:
            raise CommandError('Debe haber un solo punto de emisión activo seleccionado. Puedes indicar --punto ID.')
        try:
            comprobante = comprobante_prueba(puntos[0], secuencial)
            factura, esquema = preparar_factura(puntos[0], secuencial, xsd or ESQUEMA_FACTURA)
        except ErrorFacturaSRI as exc:
            raise CommandError(str(exc)) from exc
        clave = factura.findtext('infoTributaria/claveAcceso')
        if not enviar:
            self.stdout.write(self.style.SUCCESS('Factura de USD 1.00 preparada y validada con el XSD. Usa --enviar para transmitirla.'))
            return

        try:
            from caja.firma_sri import ErrorFirma, cargar_certificado
        except ImportError as exc:
            raise CommandError('Instala las dependencias de requirements-firma-sri.txt.') from exc
        archivo = comprobante.archivo
        if archivo.exists():
            raise CommandError(f'El secuencial ya tiene un XML guardado en {archivo}. Consulta la clave de ese archivo.')
        clave_certificado = os.environ.get('HELADERIA_FIRMA_CLAVE')
        if not clave_certificado:
            if not sys.stdin.isatty():
                raise CommandError('Abre una consola interactiva para ingresar la clave del certificado.')
            clave_certificado = getpass('Clave del certificado: ')
        try:
            xml_firmado = firmar_factura(factura, esquema, *cargar_certificado(certificado, clave_certificado))
            comprobante.guardar(xml_firmado)
        except (ErrorFacturaSRI, ErrorFirma, ErrorServicioSRI) as exc:
            raise CommandError(str(exc)) from exc
        except OSError as exc:
            raise CommandError(f'No se pudo guardar la factura firmada en {archivo}.') from exc
        self.stdout.write(f'Clave de acceso: {clave}\nXML firmado: {archivo}')
        try:
            recepcion = enviar_factura(xml_firmado)
            comprobante.guardar_resultado(recepcion)
            self.stdout.write(f'Recepción: {recepcion.estado}')
            for mensaje in recepcion.mensajes:
                self.stdout.write(mensaje)
            if recepcion.estado == 'DEVUELTA':
                raise CommandError(f'El SRI devolvió la factura. Si ya fue recibida, consulta con --consultar {clave}.')
            for espera in (3, 5, 8):
                sleep(espera)
                resultado = consultar_factura(clave)
                if resultado.estado != 'PENDIENTE':
                    comprobante.guardar_resultado(resultado)
                    break
        except ErrorServicioSRI as exc:
            raise CommandError(f'{exc} Revisa la misma factura con --consultar {clave}.') from exc
        except OSError as exc:
            raise CommandError(f'No se pudo guardar la respuesta. Revisa la factura con --consultar {clave}.') from exc
        self.mostrar_autorizacion(resultado, clave)

    def mostrar_autorizacion(self, resultado, clave):
        self.stdout.write(f'Autorización: {resultado.estado}')
        for mensaje in resultado.mensajes:
            self.stdout.write(mensaje)
        if resultado.estado == 'AUTORIZADO':
            self.stdout.write(self.style.SUCCESS(f'Factura autorizada en PRUEBAS. Número: {resultado.numero}. Fecha: {resultado.fecha}.'))
        elif resultado.estado == 'PENDIENTE':
            self.stdout.write(f'Vuelve a consultar con --consultar {clave}.')
        else:
            raise CommandError('El SRI no autorizó la factura de pruebas.')
