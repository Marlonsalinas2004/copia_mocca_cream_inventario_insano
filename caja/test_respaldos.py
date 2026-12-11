from contextlib import closing
from io import BytesIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from django.contrib.sessions.models import Session
from django.db import connection
from django.test import Client, TransactionTestCase
from django.urls import reverse

from .apoyo_pruebas import ingresar, preparar_caja_prueba
from .models import ComprobanteElectronico, Operador, RegistroAuditoria, Venta


class RespaldoManualTest(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.url = reverse('respaldo_actual')
        ingresar(self.client, 'admin')

    def test_solo_la_administracion_principal_puede_descargar_toda_la_instalacion(self):
        self.assertContains(self.client.get('/'), 'Descargar respaldo')
        self.assertEqual(Client().get(self.url, HTTP_ACCEPT='application/json').status_code, 401)
        self.assertEqual(self.client.post(self.url).status_code, 405)
        for usuario, rol in [('caja', Operador.Rol.CAJA), ('otro-admin', Operador.Rol.ADMIN)]:
            with self.subTest(rol=rol):
                cliente = Client()
                ingresar(cliente, usuario, rol)
                self.assertNotContains(cliente.get('/'), 'Descargar respaldo')
                self.assertEqual(cliente.get(self.url).status_code, 403)

    def test_archivo_descargado_restaura_ventas_y_conserva_el_xml_del_wal(self):
        preparar_caja_prueba()
        pedido = {'token': str(uuid4()), 'pago': 'efectivo', 'pedido': {'1': 1}, 'total': 150}
        venta_creada = self.client.post(reverse('cobrar'), pedido, content_type='application/json')
        self.assertEqual(venta_creada.status_code, 200)
        folio = venta_creada.json()['venta']
        venta = Venta.objects.get(pk=folio)
        interno = venta.comprobantes.get()
        clave = '1' * 49
        xml_firmado = '<?xml version="1.0" encoding="UTF-8"?><notaCredito>Devolución</notaCredito>'
        prueba = ComprobanteElectronico.objects.create(
            venta=venta, punto=venta.punto, tipo=ComprobanteElectronico.Tipo.NOTA, secuencial=1,
            fecha_emision=interno.fecha_emision, clave_acceso=clave, valor_total=venta.total_centavos,
            sri_caja_pruebas=True, sri_firmado=True, estado_sri=ComprobanteElectronico.AUTORIZADO, xml_demo=xml_firmado,
        )
        xml_actual = '<comprobanteInterno>Actualizado en el WAL</comprobanteInterno>'

        with TemporaryDirectory() as carpeta:
            origen = Path(carpeta) / 'en-uso.sqlite3'
            with closing(sqlite3.connect(origen)) as escritora:
                connection.connection.backup(escritora)
                escritora.execute('PRAGMA journal_mode=WAL')
                escritora.execute('PRAGMA wal_autocheckpoint=0')
                with escritora:
                    escritora.execute('UPDATE caja_comprobanteelectronico SET xml_demo=? WHERE id=?', (xml_actual, interno.pk))
                self.assertTrue(Path(str(origen) + '-wal').is_file())

                config = SimpleNamespace(settings_dict={'NAME': origen})
                with patch('caja.views.connection', config):
                    respuesta = self.client.get(self.url)
                with closing(respuesta):
                    self.assertEqual(respuesta.status_code, 200)
                    self.assertEqual(respuesta['Content-Type'], 'application/zip')
                    self.assertIn('attachment; filename="MoccaCream-respaldo-', respuesta['Content-Disposition'])
                    self.assertIn('no-store', respuesta['Cache-Control'])
                    datos = b''.join(respuesta.streaming_content)
                self.assertGreater(escritora.execute('SELECT COUNT(*) FROM django_session').fetchone()[0], 0)

            with ZipFile(BytesIO(datos)) as paquete:
                self.assertIsNone(paquete.testzip())
                mes = interno.fecha_emision.strftime('%Y/%m')
                ruta_interno = f'xml/operacion/internos/{mes}/comprobante-{interno.pk}.xml'
                ruta_prueba = f'xml/sri-pruebas/firmados/{mes}/{clave}.xml'
                self.assertEqual(paquete.read(ruta_interno), xml_actual.encode())
                self.assertEqual(paquete.read(ruta_prueba), xml_firmado.encode())
                copia = Path(paquete.extract('moccacream.sqlite3', carpeta))
            with closing(sqlite3.connect(copia)) as restaurada:
                self.assertEqual(restaurada.execute('PRAGMA quick_check').fetchone(), ('ok',))
                self.assertIsNone(restaurada.execute('PRAGMA foreign_key_check').fetchone())
                self.assertEqual(restaurada.execute('SELECT total_centavos FROM caja_venta WHERE id=?', (venta.pk,)).fetchone(),
                                 (venta.total_centavos,))
                for documento, xml in [(interno, xml_actual), (prueba, xml_firmado)]:
                    self.assertEqual(restaurada.execute('SELECT xml_demo FROM caja_comprobanteelectronico WHERE id=?',
                                                      (documento.pk,)).fetchone(), (xml,))
                self.assertEqual(restaurada.execute('SELECT COUNT(*) FROM django_session').fetchone(), (0,))
        self.assertTrue(Session.objects.exists())
        self.assertTrue(RegistroAuditoria.objects.filter(accion='ajustes.respaldo', operador__usuario='admin').exists())

    def test_un_respaldo_fallido_no_envia_un_archivo_parcial(self):
        with patch('caja.views.empaquetar_respaldo', side_effect=sqlite3.OperationalError('disco lleno')):
            with self.assertLogs('caja.views', level='ERROR'):
                respuesta = self.client.get(self.url)
        self.assertContains(respuesta, 'No se pudo generar el respaldo', status_code=503)
        self.assertNotIn('Content-Disposition', respuesta)
        self.assertFalse(RegistroAuditoria.objects.filter(accion='ajustes.respaldo').exists())
