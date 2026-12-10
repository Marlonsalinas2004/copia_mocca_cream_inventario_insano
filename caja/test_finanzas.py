import json
from datetime import date, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.test import TestCase
from django.utils import timezone

from .apoyo_pruebas import ingresar, preparar_caja_prueba
from .finanzas import limites_periodo
from .models import (
    CierreDiario, ComprobanteElectronico, FormaPago, Local, MovimientoCaja, Pago,
    PuntoEmision, SesionCaja, Venta,
)


class FinanzasTest(TestCase):
    def setUp(self):
        preparar_caja_prueba()
        self.punto = PuntoEmision.objects.get(pk=1)
        self.turno = SesionCaja.objects.get(punto=self.punto, fecha_cierre__isnull=True)
        self.hoy = timezone.localdate()
        ingresar(self.client, 'admin')

    def operar(self, accion, fecha=None, **datos):
        return self.client.post('/finanzas/', {'accion': accion, 'fecha_operativa': fecha or self.hoy, **datos})

    def cobrar(self, **datos):
        pedido = {'token': str(uuid4()), 'pago': 'efectivo', 'pedido': {'1': 1}, 'total': 150}
        return self.client.post('/cobrar/', json.dumps(pedido | datos), content_type='application/json')

    def test_tarjetas_exigen_autorizacion_unica_del_dia(self):
        tarjeta = lambda forma, referencia: self.cobrar(pago=forma, pagos=[{'forma': forma, 'valor': 150, 'referencia': referencia}])
        for invalida in ('', '12 34'):
            respuesta = tarjeta('tarjeta', invalida)
            self.assertEqual(respuesta.status_code, 409)
            self.assertIn('número de autorización', respuesta.json()['error'])
        self.assertEqual(tarjeta('tarjeta', 'ab4821').status_code, 200)
        pago = Pago.objects.get(referencia='AB4821')
        self.assertEqual((pago.forma.nombre, pago.forma.codigo_sri), ('Tarjeta de crédito', '19'))
        repetida = tarjeta('debito', 'AB4821')
        self.assertEqual(repetida.status_code, 409)
        self.assertIn('ya se registró hoy', repetida.json()['error'])
        self.assertEqual(tarjeta('debito', '045821').status_code, 200)
        self.assertEqual(Pago.objects.get(referencia='045821').forma.codigo_sri, '16')
        self.assertFalse(MovimientoCaja.objects.filter(venta__pagos__forma__codigo__in=['tarjeta', 'debito']).exists())

    def test_cierre_diario_consolida_turnos_y_efectivo_de_pago_mixto(self):
        for tipo, monto in [('ingreso', '20'), ('retiro', '5'), ('gasto', '1')]:
            respuesta = self.operar('movimiento', tipo=tipo, monto=monto, motivo='Prueba', sesion=self.turno.pk)
            self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(self.cobrar().status_code, 200)
        self.assertEqual(self.operar('cerrar', sesion=self.turno.pk, monto='15').status_code, 302)
        self.assertEqual(self.operar('abrir', monto='10').status_code, 302)

        pagos = [{'forma': 'efectivo', 'valor': 100}, {'forma': 'transferencia', 'valor': 50}]
        self.assertContains(self.cobrar(pagos=pagos, recibido=200), 'un solo medio de pago', status_code=409)
        self.assertEqual(self.cobrar(pago='tarjeta').status_code, 409)
        venta = self.cobrar(recibido=200).json()
        self.assertEqual(venta['cambio'], 50)
        self.assertEqual(MovimientoCaja.objects.get(venta_id=venta['venta']).monto, 150)
        turno_nuevo = SesionCaja.objects.get(punto=self.punto, fecha_cierre__isnull=True)
        respuesta = self.operar('cerrar_dia', sesion=turno_nuevo.pk, monto='11.75')
        self.assertEqual(respuesta.status_code, 302)
        cierre = CierreDiario.objects.get(punto=self.punto, fecha=self.hoy)
        self.assertEqual(cierre.balance, {'fondo': 1000, 'contado': 2675, 'diferencia': -25,
                                          'venta': 300, 'ingreso': 2000, 'retiro': -500, 'gasto': -100,
                                          'devolucion': 0, 'turnos': 2, 'esperado': 2700})
        pantalla = self.client.get(respuesta.url)
        self.assertContains(pantalla, 'Jornada cerrada')
        self.assertContains(pantalla, '-$0,25')
        self.assertEqual(self.operar('cerrar_dia').status_code, 302)
        self.assertEqual(CierreDiario.objects.count(), 1)
        self.assertContains(self.operar('abrir', monto='0'), 'El día ya tiene un cierre diario')
        self.assertEqual(self.cobrar().status_code, 409)

    def test_turno_anterior_impide_mover_efectivo_o_cobrar_hoy(self):
        ayer = self.hoy - timedelta(days=1)
        SesionCaja.objects.filter(pk=self.turno.pk).update(fecha_operativa=ayer)
        self.assertContains(self.client.get('/finanzas/'), 'Cierre pendiente')
        self.assertEqual(self.client.get('/productos/').json()['estado_caja'], 'pendiente')
        self.assertEqual(self.cobrar().status_code, 409)
        self.assertContains(self.operar('movimiento', fecha=ayer, monto='10', tipo='ingreso', motivo='prueba'),
                            'Cierra el turno anterior')
        self.assertEqual(self.operar('cerrar_dia', fecha=ayer, monto='0', sesion=self.turno.pk).status_code, 302)
        self.assertTrue(CierreDiario.objects.filter(fecha=ayer, punto=self.punto).exists())
        self.assertEqual(self.operar('abrir', monto='5').status_code, 302)
        self.assertEqual(self.cobrar().status_code, 200)

    def test_reportes_respetan_medianoche_local_y_fecha_de_devolucion(self):
        zona = ZoneInfo('America/Guayaquil')
        def venta_en(punto, instante, monto, estado=Venta.Estado.EMITIDA):
            venta = Venta.objects.create(token=uuid4(), punto=punto, empresa=punto.local.empresa, total_centavos=monto,
                                         metodo_pago='efectivo', estado=estado)
            Venta.objects.filter(pk=venta.pk).update(fecha=instante)
            Pago.objects.create(venta=venta, forma=FormaPago.objects.get(codigo='efectivo'), valor=monto)
            return venta

        anulada = venta_en(self.punto, datetime(2026, 11, 29, 23, 58, tzinfo=zona), 350, Venta.Estado.ANULADA)
        venta_en(self.punto, datetime(2026, 11, 30, 0, 2, tzinfo=zona), 150)
        venta_en(self.punto, datetime(2026, 12, 1, 0, 30, tzinfo=zona), 160)
        ComprobanteElectronico.objects.create(venta=anulada, punto=self.punto, tipo='04', secuencial=1,
                                             fecha_emision=date(2026, 12, 1), clave_acceso='LOCAL-DEV',
                                             estado_sri=ComprobanteElectronico.INTERNO, valor_total=350)
        local = Local.objects.create(empresa=self.punto.local.empresa, codigo='002', nombre='Otro local', direccion='Demo')
        segundo = PuntoEmision.objects.create(local=local, codigo='001', descripcion='Caja del otro local')
        venta_en(segundo, datetime(2026, 12, 1, 12, tzinfo=zona), 10000)

        def reporte(periodo, referencia):
            respuesta = self.client.get('/finanzas/', {'vista': 'reportes', 'periodo': periodo, 'fecha': referencia})
            self.assertEqual(respuesta.status_code, 200)
            return respuesta.context

        semana = reporte('semanal', '2026-12-01')
        self.assertEqual((semana['inicio'], semana['ultimo']), (date(2026, 11, 30), date(2026, 12, 6)))
        self.assertEqual((semana['totales']['cobrado'], semana['neto']), (310, -40))
        self.assertEqual(semana['pagos'][0]['devuelto'], 350)
        self.assertEqual(reporte('mensual', '2026-11-30')['neto'], 500)
        self.assertEqual(reporte('mensual', '2026-12-01')['neto'], -190)
        self.assertEqual(reporte('anual', '2026-08-01')['neto'], 310)
        self.assertEqual(len(reporte('anual', '2026-08-01')['filas']), 12)
        self.assertEqual(limites_periodo('mensual', date(2028, 2, 29)), (date(2028, 2, 1), date(2028, 3, 1)))

    def test_enlace_anterior_de_turnos_abre_finanzas(self):
        self.assertRedirects(self.client.get('/gestion/?seccion=caja'), '/finanzas/')
