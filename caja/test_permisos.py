import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.utils import timezone
from django.test import Client, TestCase, override_settings
from django.urls import URLPattern, reverse

from . import urls
from .apoyo_pruebas import CLAVE, PIN, ingresar, preparar_caja_prueba, preparar_operador
from .models import (Cliente, ComprobanteElectronico, Configuracion, Insumo, MovimientoInventario, Operador, Producto, Proveedor, RegistroAuditoria,
                     SesionCaja, StockLocal, Variante, Venta)
from .permisos import AUTORIZABLES, PERMISOS, PERMISOS_POR_ROL

R = Operador.Rol
JSON = {'HTTP_ACCEPT': 'application/json'}


def cliente_de(usuario, rol=None, **extra):
    cliente = Client()
    ingresar(cliente, usuario, rol, **extra)
    return cliente


def cobrar(cliente, **datos):
    pedido = {'token': str(uuid4()), 'pago': 'efectivo', 'pedido': {'1': 1}, 'total': 150}
    return cliente.post('/cobrar/', json.dumps(pedido | datos), content_type='application/json', **JSON)


class SinSesionTest(TestCase):
    def test_base_nueva_contiene_solo_el_menu_y_la_cuenta_inicial(self):
        self.assertEqual(list(Operador.objects.values_list('usuario', flat=True)), ['admin'])
        self.assertEqual(Producto.objects.count(), 50)
        self.assertEqual(Producto.objects.filter(codigo__startswith='MC-').count(), 50)
        for modelo in (Cliente, Proveedor, SesionCaja, Venta, StockLocal, MovimientoInventario):
            with self.subTest(modelo=modelo.__name__):
                self.assertFalse(modelo.objects.exists())
        # Las recetas e insumos estimados vienen cargados, pero sin stock y sin confirmar.
        self.assertTrue(Insumo.objects.exists())
        self.assertFalse(Variante.objects.filter(receta_confirmada=True).exists())

    def test_todas_las_rutas_exigen_sesion(self):
        libres = {'ingresar', 'recuperar_clave', 'restablecer_clave'}  # Públicas a propósito: recuperación de clave.
        argumentos = {'int': 1, 'uuid': uuid4()}
        for patron in urls.urlpatterns:
            if not isinstance(patron, URLPattern) or patron.name in libres:
                continue
            kwargs = {nombre: argumentos[type(conv).__name__.replace('Converter', '').lower()]
                      for nombre, conv in patron.pattern.converters.items()}
            ruta = reverse(patron.name, kwargs=kwargs)
            with self.subTest(ruta=ruta):
                pagina = self.client.get(ruta)
                self.assertEqual(pagina.status_code, 302)
                self.assertTrue(pagina['Location'].startswith('/ingresar/'))
                self.assertEqual(self.client.get(ruta, **JSON).status_code, 401)

    def test_configuracion_inicial_solo_mientras_no_hay_administrador_con_clave(self):
        Operador.objects.update(clave_hash='', pin_hash='')
        self.assertContains(self.client.get('/ingresar/'), 'Configura el acceso de Administración')
        datos = {'punto': 1, 'nueva': 'MoccaSegura-2026', 'confirmar': 'MoccaSegura-2026', 'pin': '4826'}
        self.assertEqual(self.client.post('/ingresar/', datos).status_code, 302)
        self.assertEqual(self.client.get('/').status_code, 200)
        self.assertTrue(RegistroAuditoria.objects.filter(accion='acceso.configuracion_inicial').exists())
        otro = Client()
        self.assertNotContains(otro.get('/ingresar/'), 'Configura el acceso')
        intruso = otro.post('/ingresar/', datos | {'nueva': 'Intruso-123456', 'confirmar': 'Intruso-123456'})
        self.assertNotEqual(intruso.status_code, 302)
        self.assertEqual(otro.get('/').status_code, 302)

    def test_operador_sin_clave_no_puede_ingresar(self):
        preparar_operador('admin')
        admin = Operador.objects.get(usuario='admin')
        Operador.objects.create(usuario='cajero', nombre='Caja', empresa=admin.empresa, local=admin.local)
        respuesta = self.client.post('/ingresar/', {'punto': 1, 'usuario': 'cajero', 'clave': 'lo-que-sea'})
        self.assertContains(respuesta, 'aún no tiene clave', status_code=400)

    @override_settings(HELADERIA_CONFIGURACION_INICIAL_WEB=False)
    def test_una_base_publica_requiere_configurar_admin_desde_el_servidor(self):
        datos = {'punto': 1, 'nueva': 'Helado-2026', 'confirmar': 'Helado-2026', 'pin': PIN}
        self.assertContains(self.client.get('/ingresar/'), 'Acceso pendiente de configurar', status_code=503)
        self.assertContains(self.client.post('/ingresar/', datos), 'Acceso pendiente de configurar', status_code=503)
        self.assertFalse(Operador.objects.get(usuario='admin').tiene_credencial)
        self.assertFalse(RegistroAuditoria.objects.filter(accion='acceso.configuracion_inicial').exists())
        preparar_operador('admin')
        self.assertContains(self.client.get('/ingresar/'), 'Ingresar')


class AccesoTest(TestCase):
    def test_ingreso_con_pin_y_bloqueo_por_intentos(self):
        preparar_operador('admin')
        preparar_operador('cajero')
        for _ in range(5):
            self.client.post('/ingresar/', {'punto': 1, 'usuario': 'cajero', 'clave': '0000'})
        respuesta = self.client.post('/ingresar/', {'punto': 1, 'usuario': 'cajero', 'clave': PIN})
        self.assertContains(respuesta, 'bloqueado', status_code=400)
        self.assertEqual(RegistroAuditoria.objects.filter(accion='acceso.fallido').count(), 4)
        self.assertTrue(RegistroAuditoria.objects.filter(accion='acceso.bloqueo').exists())
        Operador.objects.filter(usuario='cajero').update(bloqueado_hasta=None)
        self.assertEqual(self.client.post('/ingresar/', {'punto': 1, 'usuario': 'cajero', 'clave': PIN}).status_code, 302)

    @override_settings(HELADERIA_INACTIVIDAD_MINUTOS=15)
    def test_inactividad_cierra_la_sesion_si_se_configura_un_limite(self):
        ingresar(self.client, 'cajero')
        sesion = self.client.session
        sesion['ultima_actividad'] = int(time.time()) - 3600
        sesion.save()
        respuesta = self.client.get('/')
        self.assertIn('motivo=inactividad', respuesta['Location'])
        self.assertTrue(RegistroAuditoria.objects.filter(accion='acceso.inactividad').exists())
        self.assertEqual(self.client.get('/', **JSON).status_code, 401)

    def test_sin_limite_la_inactividad_no_cierra_la_sesion(self):
        ingresar(self.client, 'cajero')
        sesion = self.client.session
        sesion['ultima_actividad'] = int(time.time()) - 7 * 3600
        sesion.save()
        self.assertEqual(self.client.get('/').status_code, 200)
        self.assertNotContains(self.client.get('/'), 'sesion.js')

    def test_cambiar_operador_conserva_el_punto_y_pide_credenciales(self):
        ingresar(self.client, 'cajero')
        self.client.post('/salir/', {'motivo': 'cambiar'})
        self.assertEqual(self.client.get('/').status_code, 302)
        self.assertEqual(self.client.session.get('punto_id'), 1)

    def test_clave_temporal_obliga_a_cambiarla(self):
        ingresar(self.client, 'cajero', debe_cambiar_clave=True)
        self.assertRedirects(self.client.get('/'), '/clave/', fetch_redirect_response=False)
        datos = {'actual': CLAVE, 'nueva': 'Helados-Ricos-7', 'confirmar': 'Helados-Ricos-7'}
        self.assertEqual(self.client.post('/clave/', datos).status_code, 302)
        self.assertEqual(self.client.get('/').status_code, 200)

    def test_cambiar_rol_revoca_las_sesiones_abiertas(self):
        cajero = cliente_de('cajero')
        admin = cliente_de('admin')
        operador = Operador.objects.get(usuario='cajero')
        datos = {'accion': 'catalogo', 'usuario': 'cajero', 'nombre': 'Cajero', 'rol': 'admin',
                 'local': operador.local_id, 'activo': 'on', 'empresa': operador.empresa_id}
        respuesta = admin.post(f'/gestion/?seccion=organizacion&recurso=operadores&editar={operador.pk}', datos)
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn('motivo=revocada', cajero.get('/')['Location'])
        self.assertTrue(RegistroAuditoria.objects.filter(accion='operador.editar', descripcion__contains='Caja → Administración').exists())

    def test_administrador_no_puede_quitarse_su_propio_rol(self):
        admin = ingresar(self.client, 'admin')
        datos = {'accion': 'catalogo', 'usuario': 'admin', 'nombre': 'Demo', 'rol': 'caja', 'local': admin.local_id,
                 'activo': 'on', 'empresa': admin.empresa_id}
        respuesta = self.client.post(f'/gestion/?seccion=organizacion&recurso=operadores&editar={admin.pk}', datos)
        self.assertContains(respuesta, 'No puedes cambiar tu propio rol')
        self.assertEqual(Operador.objects.get(pk=admin.pk).rol, R.ADMIN)

    def test_nuevo_operador_necesita_credencial_y_recibe_clave_temporal(self):
        admin = ingresar(self.client, 'admin')
        base = {'accion': 'catalogo', 'usuario': 'nueva', 'nombre': 'Nueva', 'rol': 'caja', 'local': admin.local_id,
                'activo': 'on', 'empresa': admin.empresa_id}
        self.assertContains(self.client.post('/gestion/?seccion=organizacion&recurso=operadores', base), 'Asigna una clave o un PIN')
        self.assertContains(self.client.post('/gestion/?seccion=organizacion&recurso=operadores', base | {'pin': '1111'}),
                            'demasiado fácil')
        self.assertEqual(self.client.post('/gestion/?seccion=organizacion&recurso=operadores', base | {'pin': '5829'}).status_code, 302)
        self.assertTrue(Operador.objects.get(usuario='nueva').debe_cambiar_clave)


class MatrizPermisosTest(TestCase):
    """Cada rol contra cada pantalla: evita que un cambio futuro abra un acceso sin que nadie lo note."""
    ROLES = {'admin': R.ADMIN, 'cajero': R.CAJA}
    # ruta: (admin, caja)
    LECTURAS = {
        '/': (200, 200),
        '/productos/': (200, 200),
        '/inventario/': (200, 403),
        '/ventas/': (200, 200),
        '/finanzas/': (200, 200),
        '/finanzas/?vista=reportes': (200, 403),
        '/gestion/': (200, 200),
        '/gestion/?seccion=organizacion': (200, 403),
        '/gestion/?seccion=catalogos': (200, 403),
        '/gestion/?seccion=conteo': (200, 403),
        '/gestion/?seccion=recetas': (200, 403),
        '/gestion/?seccion=compras': (200, 403),
        '/gestion/?seccion=documentos': (200, 200),
        '/gestion/?seccion=clientes': (200, 403),
        '/gestion/?seccion=auditoria': (200, 403),
    }

    @classmethod
    def setUpTestData(cls):
        preparar_caja_prueba()
        for usuario, rol in cls.ROLES.items():
            preparar_operador(usuario, rol)

    def setUp(self):
        self.clientes = {}
        for usuario in self.ROLES:
            cliente = Client()
            cliente.post('/ingresar/', {'punto': 1, 'usuario': usuario, 'clave': CLAVE})
            self.clientes[usuario] = cliente

    def test_lecturas(self):
        for ruta, esperados in self.LECTURAS.items():
            for usuario, esperado in zip(self.ROLES, esperados, strict=True):
                with self.subTest(ruta=ruta, usuario=usuario):
                    self.assertEqual(self.clientes[usuario].get(ruta, **JSON if ruta in ('/inventario/', '/ventas/', '/productos/') else {}).status_code, esperado)

    def test_escrituras_reservadas(self):
        producto = {'nombre': 'Prueba', 'categoria': 'Helados', 'precio': 100, 'activo': True}
        ajustes = {'negocio': 'MoccaCream', 'terminal': 'Caja', 'pago_predeterminado': 'efectivo',
                   'impresion_automatica': True, 'descuento_maximo': 10}
        casos = [
            ('/productos/', producto, {'admin'}),
            ('/ajustes/', ajustes, {'admin'}),
            ('/inventario/', {'nombre': 'Canela', 'unidad': 'g', 'existencia': 10, 'minimo': 1}, {'admin'}),
        ]
        for ruta, datos, permitidos in casos:
            for usuario, cliente in self.clientes.items():
                with self.subTest(ruta=ruta, usuario=usuario):
                    if ruta == '/inventario/':
                        datos = datos | {'nombre': f'Canela {usuario}'}
                    respuesta = cliente.post(ruta, json.dumps(datos), content_type='application/json', **JSON)
                    self.assertEqual(respuesta.status_code == 403, usuario not in permitidos, respuesta.content)
        self.assertTrue(RegistroAuditoria.objects.filter(accion='permiso.denegado').exists())

    def test_menu_muestra_solo_lo_permitido(self):
        cajero = self.clientes['cajero'].get('/')
        self.assertContains(cajero, 'data-module="venta"')
        self.assertNotContains(cajero, 'data-module="inventario"')
        self.assertNotContains(cajero, 'data-module="productos"')
        self.assertNotContains(cajero, 'data-module="ajustes"')
        self.assertNotContains(self.clientes['cajero'].get('/gestion/'), 'seccion=auditoria')

    def test_solo_admin_y_caja_y_administracion_autoriza(self):
        self.assertEqual(set(R.values), {'admin', 'caja'})
        self.assertEqual(set(PERMISOS_POR_ROL), {R.ADMIN, R.CAJA})
        self.assertEqual(PERMISOS_POR_ROL[R.ADMIN], frozenset(PERMISOS))
        self.assertEqual(PERMISOS_POR_ROL[R.CAJA], {'venta.cobrar', 'ventas.ver_punto', 'caja.turno', 'comprobantes.ver'})
        self.assertLessEqual(AUTORIZABLES, PERMISOS_POR_ROL[R.ADMIN])
        self.assertFalse(AUTORIZABLES & PERMISOS_POR_ROL[R.CAJA])


class AlcanceYAutorizacionTest(TestCase):
    def setUp(self):
        preparar_caja_prueba()
        self.cajero = cliente_de('cajero', R.CAJA)
        self.admin = cliente_de('admin')

    def test_cajero_solo_ve_las_ventas_de_su_punto(self):
        venta = cobrar(self.cajero).json()
        otra = Venta.objects.create(token=uuid4(), empresa_id=1, punto_id=1, total_centavos=500, metodo_pago='efectivo')
        from .models import PuntoEmision
        segundo = PuntoEmision.objects.create(local_id=1, codigo='002', descripcion='Caja 2')
        Venta.objects.filter(pk=otra.pk).update(punto=segundo)
        folios = {fila['venta'] for fila in self.cajero.get('/ventas/', **JSON).json()['ventas']}
        self.assertIn(venta['venta'], folios)
        self.assertNotIn(otra.pk, folios)
        self.assertIn(otra.pk, {fila['venta'] for fila in self.admin.get('/ventas/', **JSON).json()['ventas']})

    def test_comprobante_interno_y_respaldo_restringido_a_administracion(self):
        venta = cobrar(self.cajero).json()
        documento = ComprobanteElectronico.objects.get(venta_id=venta['venta'])
        self.assertTrue(documento.es_interno)
        self.assertEqual(documento.numero_autorizacion, '')
        self.assertIn('<comprobanteInterno ', documento.xml_demo)
        self.assertContains(self.cajero.get(venta['ride']), 'SIN VALIDEZ TRIBUTARIA')
        with TemporaryDirectory() as carpeta:
            archivo = Path(carpeta) / 'respaldo.sqlite3'
            archivo.write_bytes(b'copia anterior')
            with override_settings(HELADERIA_RESPALDO_ANTERIOR=str(archivo)):
                url = reverse('respaldo_anterior')
                self.assertEqual(self.cajero.get(url).status_code, 403)
                respuesta = self.admin.get(url)
                self.assertEqual(respuesta['Content-Type'], 'application/vnd.sqlite3')
                self.assertEqual(b''.join(respuesta.streaming_content), b'copia anterior')
                respuesta.close()

    def test_descuento_alto_requiere_administracion(self):
        respuesta = cobrar(self.cajero, descuento=20, total=130)
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(respuesta.json()['autorizacion'], 'venta.descuento_alto')
        mal = cobrar(self.cajero, descuento=20, total=130, autorizacion={'usuario': 'admin', 'clave': '9999'})
        self.assertEqual(mal.json()['autorizacion'], 'reintentar')
        propio = cobrar(self.cajero, descuento=20, total=130, autorizacion={'usuario': 'cajero', 'clave': PIN})
        self.assertIn('otra persona', propio.json()['error'])
        preparar_operador('caja2', R.CAJA)
        otro_cajero = cobrar(self.cajero, descuento=20, total=130, autorizacion={'usuario': 'caja2', 'clave': PIN})
        self.assertEqual(otro_cajero.status_code, 403)
        bien = cobrar(self.cajero, descuento=20, total=130, autorizacion={'usuario': 'admin', 'clave': PIN})
        self.assertEqual(bien.status_code, 200)
        registro = RegistroAuditoria.objects.get(accion='venta.descuento')
        self.assertEqual((registro.operador.usuario, registro.autorizado_por.usuario), ('cajero', 'admin'))
        self.assertEqual(cobrar(self.cajero, descuento=10, total=140).status_code, 200)

    def anular(self, cliente, venta_id, **extra):
        doc = ComprobanteElectronico.objects.get(venta_id=venta_id, tipo='01')
        return cliente.post('/gestion/?seccion=documentos', {'accion': 'anular', 'documento': doc.pk, 'motivo': 'Error', **extra})

    def test_anulacion_la_hace_administracion_o_caja_con_su_autorizacion(self):
        venta = cobrar(self.cajero).json()['venta']
        self.assertContains(self.anular(self.cajero, venta), 'requiere la autorización')
        self.assertEqual(Venta.objects.get(pk=venta).estado, 'emitida')
        self.assertEqual(self.anular(self.cajero, venta, autoriza_usuario='admin', autoriza_clave=PIN).status_code, 302)
        registro = RegistroAuditoria.objects.get(accion='comprobante.anular')
        self.assertEqual(registro.autorizado_por.usuario, 'admin')

        propia = cobrar(self.admin).json()['venta']
        self.assertEqual(self.anular(self.admin, propia).status_code, 302)
        self.assertEqual(Venta.objects.get(pk=propia).estado, 'anulada')

    def test_factura_electronica_se_anula_primero_en_el_sri(self):
        venta = cobrar(self.cajero).json()['venta']
        doc = ComprobanteElectronico.objects.get(venta_id=venta, tipo='01')
        ComprobanteElectronico.objects.filter(pk=doc.pk).update(sri_caja_pruebas=True, estado_sri='pendiente')
        autoriza = {'autoriza_usuario': 'admin', 'autoriza_clave': PIN}
        self.assertNotEqual(self.anular(self.cajero, venta, **autoriza).status_code, 302)
        ComprobanteElectronico.objects.filter(pk=doc.pk).update(estado_sri='autorizado')
        self.assertContains(self.anular(self.cajero, venta, **autoriza), 'SRI en línea')
        self.assertEqual(Venta.objects.get(pk=venta).estado, 'emitida')
        sin_fecha = self.anular(self.cajero, venta, anulada_sri='on', **autoriza)
        self.assertContains(sin_fecha, 'fecha en que quedó anulada')
        hoy = timezone.localdate().isoformat()
        respuesta = self.anular(self.cajero, venta, anulada_sri='on', fecha_anulacion_sri=hoy, referencia_sri='SOL-123', **autoriza)
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(Venta.objects.get(pk=venta).estado, 'anulada')
        detalle = RegistroAuditoria.objects.get(accion='comprobante.anular').datos
        self.assertEqual((detalle['fecha_anulacion_sri'], detalle['referencia_sri']), (hoy, 'SOL-123'))

    def test_reposicion_y_merma_reservadas_a_administracion(self):
        insumo = Insumo.objects.get(nombre='Insumo de prueba')
        ruta = reverse('actualizar_insumo', args=[insumo.pk])
        merma = {'operacion': 'merma', 'cantidad': 1, 'minimo': 0}
        reposicion = {'operacion': 'entrada', 'cantidad': 5, 'minimo': 0}
        for movimiento in (reposicion, merma):
            self.assertEqual(self.cajero.post(ruta, json.dumps(movimiento), content_type='application/json', **JSON).status_code, 403)
            self.assertEqual(self.admin.post(ruta, json.dumps(movimiento), content_type='application/json', **JSON).status_code, 200)
        self.assertEqual(RegistroAuditoria.objects.get(accion='inventario.merma').operador.usuario, 'admin')

    def test_retiro_de_cajero_requiere_autorizacion(self):
        from .models import SesionCaja
        turno = SesionCaja.objects.get(punto_id=1, fecha_cierre__isnull=True)
        cobrar(self.cajero)
        datos = {'accion': 'movimiento', 'tipo': 'retiro', 'monto': '1', 'motivo': 'Cambio', 'sesion': turno.pk,
                 'fecha_operativa': turno.fecha_operativa}
        self.assertContains(self.cajero.post('/finanzas/', datos), 'requieren la autorización')
        ingreso = datos | {'tipo': 'ingreso'}
        self.assertEqual(self.cajero.post('/finanzas/', ingreso).status_code, 302)
        autorizado = datos | {'autoriza_usuario': 'admin', 'autoriza_clave': PIN}
        self.assertEqual(self.cajero.post('/finanzas/', autorizado).status_code, 302)
        self.assertEqual(RegistroAuditoria.objects.get(accion='caja.retiro').autorizado_por.usuario, 'admin')

    def test_diferencia_y_cierre_diario_se_autorizan_desde_administracion(self):
        from .models import SesionCaja
        turno = SesionCaja.objects.get(punto_id=1, fecha_cierre__isnull=True)
        datos = {'sesion': turno.pk, 'fecha_operativa': turno.fecha_operativa, 'monto': '1'}
        for accion in ('cerrar', 'cerrar_dia'):
            respuesta = self.cajero.post('/finanzas/', datos | {'accion': accion})
            self.assertContains(respuesta, 'requiere la autorización de Administración')
        autorizado = datos | {'accion': 'cerrar_dia', 'autoriza_usuario': 'admin', 'autoriza_clave': PIN}
        self.assertEqual(self.cajero.post('/finanzas/', autorizado).status_code, 302)
        for accion in ('caja.cerrar', 'caja.cierre_dia'):
            registro = RegistroAuditoria.objects.get(accion=accion)
            self.assertEqual((registro.operador.usuario, registro.autorizado_por.usuario), ('cajero', 'admin'))

    def test_bitacora_no_se_puede_modificar(self):
        registro = RegistroAuditoria.objects.first()
        registro.descripcion = 'alterado'
        with self.assertRaises(PermissionError):
            registro.save()
        with self.assertRaises(PermissionError):
            registro.delete()
        with self.assertRaises(PermissionError):
            RegistroAuditoria.objects.all().update(descripcion='x')
        with self.assertRaises(PermissionError):
            RegistroAuditoria.objects.all().delete()


@override_settings(HELADERIA_INACTIVIDAD_MINUTOS=1)
class PulsoTest(TestCase):
    def test_pulso_mantiene_la_sesion(self):
        ingresar(self.client, 'cajero')
        self.assertEqual(self.client.get('/sesion/', **JSON).status_code, 204)


class ClientesTest(TestCase):
    def setUp(self):
        preparar_caja_prueba()
        self.cajero = cliente_de('cajero', R.CAJA)

    def buscar(self, cliente, identificacion, tipo='05'):
        return cliente.get('/clientes/buscar/', {'tipo': tipo, 'identificacion': identificacion}, **JSON)

    def comprador(self, **datos):
        return {'modo': 'datos', 'tipo': '05', 'identificacion': '1712345678', 'nombre': 'Ana Pérez'} | datos

    def test_cliente_nuevo_se_guarda_y_luego_se_autocompleta(self):
        self.assertIsNone(self.buscar(self.cajero, '1712345678').json()['cliente'])
        datos = self.comprador(correo='ana@ejemplo.ec', direccion='Av. Amazonas', telefono='0991234567')
        self.assertEqual(cobrar(self.cajero, comprador=datos).status_code, 200)
        ficha = self.buscar(self.cajero, '1712345678').json()['cliente']
        self.assertEqual(ficha, {'tipo': '05', 'nombre': 'Ana Pérez', 'correo': 'ana@ejemplo.ec',
                                 'direccion': 'Av. Amazonas', 'telefono': '0991234567'})
        self.assertTrue(RegistroAuditoria.objects.filter(accion='cliente.consulta').exists())

    def test_autocompleta_tambien_en_modo_certificacion_sri(self):
        cobrar(self.cajero, comprador=self.comprador())
        with self.settings(HELADERIA_CAJA_SRI_PRUEBAS=True):
            ficha = self.buscar(self.cajero, '1712345678').json()['cliente']
        self.assertEqual(ficha['nombre'], 'Ana Pérez')

    def test_consumidor_final_hasta_50_dolares(self):
        Configuracion.objects.update_or_create(pk=1, defaults={'exigir_receta': False})
        grande = {'pedido': {'1': 34}, 'total': 5100}
        respuesta = cobrar(self.cajero, **grande)
        self.assertEqual(respuesta.status_code, 409)
        self.assertIn('consumidor final', respuesta.json()['error'])
        self.assertEqual(cobrar(self.cajero, comprador=self.comprador(), **grande).status_code, 200)
        self.assertEqual(cobrar(self.cajero, pedido={'1': 33}, total=4950).status_code, 200)

    def test_campo_vacio_no_borra_el_dato_guardado_y_una_correccion_lo_actualiza(self):
        cobrar(self.cajero, comprador=self.comprador(correo='ana@ejemplo.ec', telefono='0991234567'))
        respuesta = cobrar(self.cajero, comprador=self.comprador(nombre='Ana María Pérez', telefono='0987654321'))
        self.assertEqual(respuesta.status_code, 200)
        ficha = self.buscar(self.cajero, '1712345678').json()['cliente']
        self.assertEqual((ficha['nombre'], ficha['correo'], ficha['telefono']), ('Ana María Pérez', 'ana@ejemplo.ec', '0987654321'))
        venta = Venta.objects.get(pk=respuesta.json()['venta'])
        self.assertEqual(venta.comprador['correo'], 'ana@ejemplo.ec')

    def test_busqueda_protegida_validada_y_limitada(self):
        self.assertEqual(self.buscar(self.cajero, '17123').status_code, 400)
        self.assertEqual(self.buscar(self.cajero, '9999999999999', '04').status_code, 400)
        self.assertEqual(self.buscar(self.cajero, '١٧١٢٣٤٥٦٧٨').status_code, 400)
        for numero in range(30):
            self.buscar(self.cajero, f'17000000{numero:02d}')
        self.assertEqual(self.buscar(self.cajero, '1799999999').status_code, 429)


class FichaClientesTest(TestCase):
    def setUp(self):
        preparar_caja_prueba()
        self.cajero = cliente_de('cajero', R.CAJA)
        self.admin = cliente_de('admin')
        datos = {'modo': 'datos', 'tipo': '05', 'identificacion': '1712345678', 'nombre': 'Ana Pérez', 'correo': 'ana@ejemplo.ec'}
        self.venta = cobrar(self.cajero, comprador=datos).json()
        from .models import Cliente
        self.ficha = Cliente.objects.get(identificacion='1712345678')

    def test_listado_y_ficha_con_compras(self):
        listado = self.admin.get('/gestion/', {'seccion': 'clientes', 'q': '17123'})
        self.assertContains(listado, 'Ana Pérez')
        self.assertNotContains(listado, 'Consumidor final')
        ficha = self.admin.get('/gestion/', {'seccion': 'clientes', 'cliente': self.ficha.pk})
        self.assertContains(ficha, f'#{self.venta["venta"]:06d}')
        self.assertTrue(RegistroAuditoria.objects.filter(accion='cliente.ver', operador__usuario='admin').exists())
        ruta = f'/gestion/?seccion=clientes&cliente={self.ficha.pk}'
        self.assertEqual(self.cajero.post(ruta, {'accion': 'anonimizar', 'motivo': 'Prueba'}).status_code, 403)

    def test_administracion_corrige_y_elimina_datos_personales(self):
        ruta = f'/gestion/?seccion=clientes&cliente={self.ficha.pk}'
        datos = {'accion': 'cliente', 'tipo_identificacion': self.ficha.tipo_identificacion_id, 'identificacion': '1712345678',
                 'nombre': 'Ana María Pérez', 'correo': 'ana@ejemplo.ec', 'direccion': '', 'telefono': '0991234567'}
        self.assertEqual(self.admin.post(ruta, datos).status_code, 302)
        self.assertFalse(RegistroAuditoria.objects.filter(descripcion__contains='Ana').exists())
        self.assertEqual(self.admin.post(ruta, {'accion': 'anonimizar', 'motivo': 'Solicitud del titular'}).status_code, 302)
        self.ficha.refresh_from_db()
        self.assertEqual((self.ficha.nombre, self.ficha.correo, self.ficha.telefono), ('Datos eliminados', '', ''))
        self.assertIsNone(self.cajero.get('/clientes/buscar/', {'tipo': '05', 'identificacion': '1712345678'}, **JSON).json()['cliente'])
        venta = Venta.objects.get(pk=self.venta['venta'])
        self.assertEqual(venta.comprador['nombre'], 'Ana Pérez')

    def test_aviso_de_privacidad_en_el_comprobante(self):
        venta = Venta.objects.get(pk=self.venta['venta'])
        self.assertContains(self.cajero.get(f'/ride/{venta.token}/'), 'Aviso de privacidad')
        final = Venta.objects.get(pk=cobrar(self.cajero).json()['venta'])
        self.assertNotContains(self.cajero.get(f'/ride/{final.token}/'), 'Aviso de privacidad')
        ajustes = {'negocio': 'MoccaCream', 'terminal': 'Caja', 'pago_predeterminado': 'efectivo',
                   'impresion_automatica': True, 'descuento_maximo': 10, 'aviso_privacidad': 'Texto nuevo del aviso.'}
        self.assertEqual(self.admin.post('/ajustes/', json.dumps(ajustes), content_type='application/json', **JSON).status_code, 200)
        anterior = self.cajero.get(f'/ride/{venta.token}/')
        self.assertContains(anterior, 'Aviso de privacidad')
        self.assertNotContains(anterior, 'Texto nuevo del aviso.')
