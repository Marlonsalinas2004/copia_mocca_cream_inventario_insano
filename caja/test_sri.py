from base64 import b64decode
from datetime import datetime, timedelta, timezone
from importlib.util import find_spec
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import Mock, patch
from uuid import uuid4

from django.core.management import call_command
from django.core.management.base import CommandError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.utils import timezone as django_timezone

from caja.apoyo_pruebas import CLAVE, ingresar, preparar_caja_prueba, preparar_operador
from caja.models import (ComprobanteElectronico, Empresa, FormaPago, Local, Operador, PuntoEmision, RegistroAuditoria,
                         StockLocal, Venta)


def certificado_sintetico():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import pkcs12
    from cryptography.x509.oid import NameOID

    privada = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ahora = datetime.now(timezone.utc)
    nombre = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Emisor ficticio')])
    cert = (x509.CertificateBuilder().subject_name(nombre).issuer_name(nombre).public_key(privada.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(ahora - timedelta(days=1))
            .not_valid_after(ahora + timedelta(days=1)).sign(privada, hashes.SHA256()))
    return pkcs12.serialize_key_and_certificates(
        b'prueba', privada, cert, None, serialization.BestAvailableEncryption(b'clave-sintetica'),
    )


@skipUnless(all(find_spec(paquete) for paquete in ('cryptography', 'lxml', 'xmlsec')),
            'Requiere las dependencias opcionales de firma SRI.')
class FacturaPruebasSRITest(TestCase):
    def setUp(self):
        empresa = Empresa.objects.create(ruc='0000000000001', razon_social='Emisor ficticio',
                                         direccion_matriz='Dirección de prueba', regimen='RIMPE - Negocio Popular')
        local = Local.objects.create(empresa=empresa, codigo='001', nombre='Prueba', direccion='Dirección de prueba')
        self.punto = PuntoEmision.objects.create(local=local, codigo='001')
        FormaPago.objects.update_or_create(codigo='efectivo', defaults={'codigo_sri': '01', 'activa': True})

    def test_preparacion_sin_firma_ni_red(self):
        salida = StringIO()
        with patch('caja.servicio_sri.HTTPSConnection') as conexion:
            call_command('probar_factura_sri', punto=self.punto.pk, stdout=salida)
        conexion.assert_not_called()
        self.assertIn('Factura de USD 1.00 preparada', salida.getvalue())

    def test_ingreso_distingue_la_caja_de_pruebas_antes_de_entrar(self):
        preparar_operador('admin')
        self.assertNotContains(self.client.get('/ingresar/'), 'Caja de pruebas del SRI')
        with self.settings(HELADERIA_CAJA_SRI_PRUEBAS=True):
            ingreso = self.client.get('/ingresar/')
            self.assertContains(ingreso, '<h1>Caja de pruebas del SRI</h1>', html=True)
            self.assertContains(ingreso, '· Pruebas SRI')

    def test_arranque_carga_certificado_y_rechaza_clave_incorrecta(self):
        from caja.firma_automatica import activar_firma_al_arrancar, error_firma_arranque, firma_activa

        empresa = self.punto.local.empresa
        with (TemporaryDirectory() as temporal,
              self.settings(HELADERIA_CAJA_SRI_PRUEBAS=True),
              patch('caja.firma_automatica._firmas', {}),
              patch('caja.firma_automatica._trabajador', None),
              patch('caja.firma_automatica.Thread') as trabajador):
            archivo = Path(temporal) / 'certificado.p12'
            archivo.write_bytes(certificado_sintetico())
            variables = {'HELADERIA_FIRMA_P12': str(archivo), 'HELADERIA_FIRMA_RUC': empresa.ruc}
            with patch.dict('os.environ', variables | {'HELADERIA_FIRMA_CLAVE': 'clave-incorrecta'}):
                with self.assertLogs('caja.firma_automatica', level='WARNING'):
                    activar_firma_al_arrancar()
                self.assertIn('No se pudo abrir el PKCS#12', error_firma_arranque())
                self.assertIsNone(firma_activa(empresa.pk, empresa.ruc))
                trabajador.assert_not_called()
            with patch.dict('os.environ', variables | {'HELADERIA_FIRMA_CLAVE': 'clave-sintetica'}):
                activar_firma_al_arrancar()
                self.assertEqual(error_firma_arranque(), '')
                self.assertIsNotNone(firma_activa(empresa.pk, empresa.ruc))
                self.assertIsNone(firma_activa(empresa.pk, '0000000001001'))
                trabajador.return_value.start.assert_called_once()

    def test_firma_activada_encola_cobro_y_autoriza_sin_pedir_una_clave_por_venta(self):
        from caja.firma_automatica import procesar_pendientes
        from caja.servicio_sri import ResultadoSRI

        ingresar(self.client, 'admin')
        punto = PuntoEmision.objects.select_related('local__empresa').get(pk=1)
        Empresa.objects.filter(pk=punto.local.empresa_id).update(ruc='0000000001001', razon_social='Emisor de ensayo',
            regimen='RIMPE - Negocio Popular', direccion_matriz='Matriz de ensayo')
        Local.objects.filter(pk=punto.local_id).update(direccion='Establecimiento de ensayo')
        producto, _ = preparar_caja_prueba()
        producto.codigo = 'ENSAYO'
        producto.save(update_fields=['codigo'])
        pedido = {'token': str(uuid4()), 'pago': 'efectivo', 'pedido': {str(producto.pk): 1}, 'total': 150}
        with (self.settings(HELADERIA_CAJA_SRI_PRUEBAS=True),
              patch.dict('os.environ', HELADERIA_FIRMA_P12='', HELADERIA_FIRMA_CLAVE=''),
              patch('caja.firma_automatica._firmas', {}),
              patch('caja.firma_automatica._trabajador', None),
              patch('caja.firma_automatica.Thread'),
              patch('caja.facturacion_caja.enviar_factura', return_value=ResultadoSRI('RECIBIDA')) as enviar,
              patch('caja.facturacion_caja.consultar_factura') as consultar):
            activacion = self.client.post('/gestion/sri-pruebas/firma/', {'accion': 'activar',
                'certificado': SimpleUploadedFile('prueba.p12', certificado_sintetico()),
                'clave_certificado': 'clave-sintetica'}, secure=True, follow=True)
            self.assertContains(activacion, 'Firma automática activa')
            desactivar = lambda **datos: self.client.post('/gestion/sri-pruebas/firma/', {'accion': 'detener', **datos}, secure=True, follow=True)
            self.assertContains(desactivar(), 'Clave incorrecta')
            self.assertContains(desactivar(clave_confirmacion='mala'), 'Firma automática activa')
            self.assertContains(desactivar(clave_confirmacion=CLAVE), 'Firma automática desactivada')
            self.assertTrue(RegistroAuditoria.objects.filter(accion='sri.firma_desactivada').exists())
            activacion = self.client.post('/gestion/sri-pruebas/firma/', {'accion': 'activar',
                'certificado': SimpleUploadedFile('prueba.p12', certificado_sintetico()),
                'clave_certificado': 'clave-sintetica'}, secure=True, follow=True)
            self.assertContains(activacion, 'Firma automática activa')
            with self.captureOnCommitCallbacks(execute=True) as al_confirmar:
                cobro = self.client.post('/cobrar/', json.dumps(pedido), content_type='application/json')
                self.assertEqual(cobro.status_code, 200, cobro.content)
            self.assertEqual(len(al_confirmar), 1)
            doc = ComprobanteElectronico.objects.get(venta__token=pedido['token'], sri_automatico=True)
            self.assertContains(self.client.get(cobro.json()['ride'], secure=True), 'Firma y autorización en proceso automático')
            enviar.assert_not_called()
            procesar_pendientes()
            doc.refresh_from_db()
            self.assertTrue(doc.sri_firmado)
            self.assertEqual(doc.estado_sri, ComprobanteElectronico.RECIBIDO)
            consultar.return_value = ResultadoSRI('AUTORIZADO', numero=doc.clave_acceso, fecha='2026-12-08T12:00:00-05:00')
            ComprobanteElectronico.objects.filter(pk=doc.pk).update(sri_proximo_intento=django_timezone.now())
            procesar_pendientes()
            self.assertContains(self.client.get(cobro.json()['ride']), 'Descargar RIDE (PDF)')
            enviar.assert_called_once()
            if find_spec('reportlab'):
                pdf = self.client.get(f'{cobro.json()["ride"]}sri/pdf/')
                self.assertEqual(pdf.status_code, 200)
                self.assertEqual(pdf['Content-Type'], 'application/pdf')
                self.assertTrue(pdf.content.startswith(b'%PDF-'))

    def test_envio_y_consulta_reservan_secuencial_sin_registrar_venta(self):
        from caja.firma_sri import DS
        from caja.servicio_sri import AUTORIZACION, HOST_PRUEBAS, RECEPCION, SOAP, leer_xml

        clave = ''
        consultas = 0

        def responder():
            nonlocal clave, consultas
            args, kwargs = conexion.return_value.request.call_args
            sobre = leer_xml(kwargs['body'])
            llamada = sobre.find(f'{{{SOAP}}}Body')[0]
            if args[1].endswith('/RecepcionComprobantesOffline'):
                self.assertEqual(llamada.tag, f'{{{RECEPCION}}}validarComprobante')
                factura = leer_xml(b64decode(llamada.findtext('xml'), validate=True))
                self.assertIsNotNone(factura.find(f'{{{DS}}}Signature'))
                self.assertEqual(factura.findtext('infoTributaria/ambiente'), '1')
                clave = factura.findtext('infoTributaria/claveAcceso')
                espacio, respuesta = RECEPCION, 'validarComprobanteResponse'
                datos = '<RespuestaRecepcionComprobante><estado>RECIBIDA</estado></RespuestaRecepcionComprobante>'
            else:
                consultas += 1
                self.assertEqual(llamada.tag, f'{{{AUTORIZACION}}}autorizacionComprobante')
                self.assertEqual(llamada.findtext('claveAccesoComprobante'), clave)
                espacio, respuesta = AUTORIZACION, 'autorizacionComprobanteResponse'
                resultado = '<numeroComprobantes>0</numeroComprobantes>'
                if consultas == 2:
                    resultado = (f'<numeroComprobantes>1</numeroComprobantes><autorizaciones><autorizacion>'
                                 f'<estado>AUTORIZADO</estado><numeroAutorizacion>{clave}</numeroAutorizacion>'
                                 '<fechaAutorizacion>2026-12-08T12:00:00-05:00</fechaAutorizacion>'
                                 '<ambiente>PRUEBAS</ambiente></autorizacion></autorizaciones>')
                datos = ('<RespuestaAutorizacionComprobante>'
                         f'<claveAccesoConsultada>{clave}</claveAccesoConsultada>{resultado}'
                         '</RespuestaAutorizacionComprobante>')
            xml = f'<s:Envelope xmlns:s="{SOAP}"><s:Body><r:{respuesta} xmlns:r="{espacio}">{datos}</r:{respuesta}></s:Body></s:Envelope>'
            respuesta_http = Mock(status=200)
            respuesta_http.read.return_value = xml.encode()
            return respuesta_http

        ventas = Venta.objects.count()
        salida = StringIO()
        with TemporaryDirectory() as temporal:
            base = Path(temporal)
            certificado = base / 'prueba.p12'
            certificado.write_bytes(certificado_sintetico())
            with (self.settings(BASE_DIR=base),
                  patch.dict('os.environ', HELADERIA_FIRMA_CLAVE='clave-sintetica'),
                  patch('caja.management.commands.probar_factura_sri.sleep'),
                  patch('caja.servicio_sri.HTTPSConnection') as conexion):
                conexion.return_value.getresponse.side_effect = responder
                call_command('probar_factura_sri', enviar=True, punto=self.punto.pk, certificado=certificado,
                             stdout=salida)
                self.assertIn('Factura autorizada en PRUEBAS', salida.getvalue())
                self.assertEqual(len(list((base / '.sri-pruebas').glob('*.xml'))), 1)
                with self.assertRaisesMessage(CommandError, 'El secuencial ya tiene un XML guardado'):
                    call_command('probar_factura_sri', enviar=True, punto=self.punto.pk, certificado=certificado)
                self.assertEqual(conexion.call_count, 3)
                self.assertEqual(conexion.call_args.args, (HOST_PRUEBAS,))
        self.assertEqual(Venta.objects.count(), ventas)

    def test_cobro_con_inventario_genera_factura_y_reintenta_los_mismos_bytes(self):
        from caja.servicio_sri import ErrorServicioSRI, ResultadoSRI, leer_xml

        ingresar(self.client, 'admin')
        punto = PuntoEmision.objects.select_related('local__empresa').get(pk=1)
        Empresa.objects.filter(pk=punto.local.empresa_id).update(ruc='0000000001001', razon_social='Emisor de ensayo',
            regimen='RIMPE - Negocio Popular', direccion_matriz='Matriz de ensayo')
        Local.objects.filter(pk=punto.local_id).update(direccion='Establecimiento de ensayo')
        producto, insumo = preparar_caja_prueba()
        producto.codigo = 'PRODUCTO-ENSAYO'
        producto.save(update_fields=['codigo'])
        token = str(uuid4())
        pedido = {'token': token, 'pago': 'efectivo', 'pedido': {str(producto.pk): 1}, 'total': 150, 'recibido': 500}
        with (self.settings(HELADERIA_CAJA_SRI_PRUEBAS=True),
              patch.dict('os.environ', HELADERIA_FIRMA_P12='', HELADERIA_FIRMA_CLAVE=''),
              patch('caja.facturacion_caja.enviar_factura') as enviar,
              patch('caja.facturacion_caja.consultar_factura') as consultar):
            cobro = self.client.post('/cobrar/', json.dumps(pedido), content_type='application/json')
            self.assertEqual(cobro.status_code, 200, cobro.content)
            repetido = self.client.post('/cobrar/', json.dumps(pedido), content_type='application/json')
            self.assertEqual(repetido.json(), cobro.json())
            comprobante = ComprobanteElectronico.objects.get(venta__token=token, sri_caja_pruebas=True)
            clave = comprobante.clave_acceso
            self.assertEqual(StockLocal.objects.get(insumo=insumo, local_id=punto.local_id).cantidad, 99)
            self.assertEqual(cobro.json()['estado_sri'], 'Pendiente')
            ride = cobro.json()['ride']
            self.assertContains(self.client.get(ride, secure=True), 'PRODUCTO-ENSAYO')
            self.assertContains(self.client.get(ride, secure=True), 'Firmar y enviar al SRI')

            ruta = f'{ride}sri/'
            enviar.side_effect = [ErrorServicioSRI('Corte simulado'), ResultadoSRI('RECIBIDA')]
            certificado = SimpleUploadedFile('prueba.p12', certificado_sintetico())
            incierta = self.client.post(ruta, {'accion': 'enviar', 'certificado': certificado,
                'clave_certificado': 'clave-sintetica'}, secure=True, follow=True)
            self.assertContains(incierta, 'Corte simulado')
            comprobante.refresh_from_db()
            self.assertTrue(comprobante.sri_firmado)
            self.assertEqual(comprobante.intentos, 1)
            self.assertEqual(comprobante.clave_acceso, clave)

            consultar.return_value = ResultadoSRI('PENDIENTE')
            recibida = self.client.post(ruta, {'accion': 'enviar'}, secure=True, follow=True)
            self.assertContains(recibida, 'Recibida por el SRI')
            consultar.assert_called_with(clave)
            firmado = enviar.call_args.args[0]
            self.assertEqual(enviar.call_args_list[0].args[0], firmado)
            xml = leer_xml(firmado)
            self.assertEqual(xml.findtext('infoFactura/importeTotal'), '1.50')
            self.assertEqual(xml.findtext('detalles/detalle/codigoPrincipal'), 'PRODUCTO-ENSAYO')
            self.assertEqual(self.client.get(f'{ruta}xml/').content, firmado)

            consultar.return_value = ResultadoSRI('AUTORIZADO', numero=clave, fecha='2026-12-08T12:00:00-05:00')
            autorizada = self.client.post(ruta, {'accion': 'consultar'}, secure=True, follow=True)
            self.assertContains(autorizada, 'SRI · PRUEBAS · Autorizada')
            self.assertContains(autorizada, '01 – Sin utilización del sistema financiero (efectivo)')
            self.assertContains(autorizada, '<span>IVA aplicado (0 %)</span><span>$0,00</span>', html=True)
            self.assertContains(autorizada, '<span>Valor pagado</span><span>$1,50</span>', html=True)
            self.assertContains(autorizada, '<span>Efectivo entregado</span><span>$5,00</span>', html=True)
            self.assertContains(autorizada, '<span>Cambio a devolver</span><span>$3,50</span>', html=True)
            self.assertEqual(xml.findtext('infoFactura/pagos/pago/formaPago'), '01')
            historial = self.client.get('/ventas/', {'folio': cobro.json()['folio']})
            self.assertEqual(historial.json()['ventas'][0]['estado_sri'], 'Autorizada')
            self.assertEqual(enviar.call_count, 2)

            segundo = pedido | {'token': str(uuid4()), 'descuento': 10, 'total': 140, 'comprador': {
                'modo': 'datos', 'tipo': '06', 'identificacion': 'TEST12345', 'nombre': 'Cliente de ensayo'}}
            venta_identificada = self.client.post('/cobrar/', json.dumps(segundo), content_type='application/json')
            self.assertEqual(venta_identificada.status_code, 200, venta_identificada.content)
            otra = ComprobanteElectronico.objects.get(venta__token=segundo['token'], sri_caja_pruebas=True)
            xml = leer_xml(otra.xml_demo.encode())
            self.assertEqual(xml.findtext('infoFactura/identificacionComprador'), 'TEST12345')
            self.assertEqual(xml.findtext('infoFactura/totalDescuento'), '0.10')
            self.assertEqual(xml.findtext('infoFactura/importeTotal'), '1.40')
            self.assertEqual(StockLocal.objects.get(insumo=insumo, local_id=punto.local_id).cantidad, 98)

    def test_gestion_envia_y_consulta_sin_guardar_certificado_ni_venta(self):
        from caja.servicio_sri import ErrorServicioSRI, ResultadoSRI, leer_xml

        ruta = '/gestion/?seccion=sri'
        punto = self.punto
        ingresar(self.client, 'admin', punto=punto.pk, empresa=punto.local.empresa, local=punto.local)
        cajero = Client()
        ingresar(cajero, 'cajero-sri', Operador.Rol.CAJA, punto=punto.pk,
                 empresa=punto.local.empresa, local=punto.local)
        self.assertEqual(cajero.get(ruta).status_code, 403)
        descarga = '/gestion/sri-pruebas/1/xml/'
        self.assertEqual(cajero.get(descarga).status_code, 403)
        ventas = Venta.objects.count()
        with (TemporaryDirectory() as temporal,
              self.settings(BASE_DIR=Path(temporal)),
              patch.dict('os.environ', HELADERIA_FIRMA_P12='', HELADERIA_FIRMA_CLAVE=''),
              patch('caja.servicio_sri.enviar_factura', return_value=ResultadoSRI('RECIBIDA')) as enviar,
              patch('caja.servicio_sri.consultar_factura') as consultar):
            datos = {'accion': 'enviar', 'secuencial': 1, 'clave_certificado': 'clave-sintetica'}
            bloqueada = self.client.post(ruta, datos, REMOTE_ADDR='192.0.2.25')
            self.assertContains(bloqueada, 'mediante HTTPS')
            enviar.assert_not_called()
            certificado = SimpleUploadedFile('prueba.p12', certificado_sintetico())
            enviada = self.client.post(ruta, datos | {'certificado': certificado}, secure=True, follow=True)
            self.assertContains(enviada, 'Factura 000000001')
            self.assertContains(enviada, 'RECIBIDA')
            xml_firmado = enviar.call_args.args[0]
            clave = leer_xml(xml_firmado).findtext('infoTributaria/claveAcceso')
            self.assertNotContains(enviada, 'clave-sintetica')
            self.assertEqual(list(Path(temporal).rglob('*.p12')), [])

            consultar.return_value = ResultadoSRI('PENDIENTE')
            peticion = {'accion': 'consultar', 'secuencial': '000000001'}
            pendiente = self.client.post(ruta, peticion, secure=True)
            self.assertContains(pendiente, 'todavía está procesando')
            consultar.return_value = ResultadoSRI('AUTORIZADO', numero=clave, fecha='2026-12-08T12:00:00-05:00')
            autorizada = self.client.post(ruta, peticion, secure=True)
            self.assertContains(autorizada, 'AUTORIZADO')
            self.assertContains(self.client.get(ruta, secure=True), clave)
            consultar.assert_called_with(clave)
            consultar.side_effect = ErrorServicioSRI('Sin conexión al SRI.')
            guardada = self.client.post(ruta, peticion, secure=True)
            self.assertContains(guardada, 'Se muestra la autorización guardada.')
            self.assertContains(guardada, 'AUTORIZADO')
            respuesta_xml = self.client.get(descarga)
            try:
                self.assertEqual(b''.join(respuesta_xml.streaming_content), xml_firmado)
            finally:
                respuesta_xml.close()
            enviar.assert_called_once()
        self.assertEqual(Venta.objects.count(), ventas)


class LineasFacturaTest(TestCase):
    def detalle(self, **datos):
        from types import SimpleNamespace
        base = {'codigo': 'MC-BUBBLE-TEA', 'nombre': 'Bubble tea · Personal', 'cantidad': 1, 'precio_centavos': 340,
                'toppings': [], 'descuento': 0}
        return SimpleNamespace(**(base | datos))

    def test_cada_adicion_pagada_va_en_su_propia_linea(self):
        from caja.factura_sri import lineas_factura

        self.assertEqual(lineas_factura(self.detalle()), [('MC-BUBBLE-TEA', 'Bubble tea · Personal', 1, 340, 0, 340)])
        extras = [{'nombre': 'Caramelo', 'precio': 100}, {'nombre': 'Crema chantilly', 'precio': 100}]
        self.assertEqual(lineas_factura(self.detalle(cantidad=2, toppings=extras)), [
            ('MC-BUBBLE-TEA', 'Bubble tea · Personal', 2, 340, 0, 680),
            ('ADI-CARAMELO', 'Adición Caramelo', 2, 100, 0, 200),
            ('ADI-CREMA-CHANTILLY', 'Adición Crema chantilly', 2, 100, 0, 200)])

    def test_opciones_sin_costo_se_nombran_en_el_producto(self):
        from caja.factura_sri import lineas_factura

        lineas = lineas_factura(self.detalle(nombre='Fruppé · Personal', toppings=[{'nombre': 'Maracuyá', 'precio': 0}]))
        self.assertEqual([linea[1] for linea in lineas], ['Fruppé · Personal + Maracuyá'])

    def test_toppings_por_cantidad_se_facturan_con_su_precio_unitario(self):
        from caja.factura_sri import lineas_factura

        toppings = [{'nombre': '5 toppings incluidos', 'precio': 0},
                    {'nombre': 'Topping adicional', 'precio': 100, 'cantidad': 2}]
        detalle = self.detalle(codigo='MC-HELADO-SUAVE', nombre='Helado suave · Mediano', cantidad=3,
                               precio_centavos=275, toppings=toppings)
        self.assertEqual(lineas_factura(detalle), [
            ('MC-HELADO-SUAVE', 'Helado suave · Mediano + 5 toppings incluidos', 3, 275, 0, 825),
            ('ADI-TOPPING-ADICIONAL', 'Adición Topping adicional', 6, 50, 0, 300),
        ])

    def test_el_descuento_se_reparte_sin_perder_centavos(self):
        from caja.factura_sri import lineas_factura

        lineas = lineas_factura(self.detalle(toppings=[{'nombre': 'Coco', 'precio': 100}], descuento=33))
        self.assertEqual(sum(linea[4] for linea in lineas), 33)
        self.assertEqual(sum(linea[5] for linea in lineas), 440 - 33)
        self.assertTrue(all(0 <= linea[4] <= linea[2] * linea[3] for linea in lineas))
