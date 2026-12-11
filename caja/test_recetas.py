import json
from decimal import Decimal
from uuid import uuid4

from django.test import Client, TestCase

from .apoyo_pruebas import ingresar, preparar_caja_prueba
from .models import (Configuracion, EmpaqueTamano, Insumo, MovimientoInventario, Opcion, Operador, Producto, RecetaVariante,
                     RegistroAuditoria, StockLocal, Tamano, Variante, Venta)

JSON = {'HTTP_ACCEPT': 'application/json'}
R = Operador.Rol


def cliente(usuario, rol=None):
    nuevo = Client()
    ingresar(nuevo, usuario, rol)
    return nuevo


def datos_formulario(respuesta):
    """Reproduce lo que enviaría el navegador con los valores que muestra el editor."""
    datos = {'accion': 'receta'}
    for bloque in respuesta.context['recetas']['bloques']:
        formulario, filas = bloque['form'], bloque['filas']
        if formulario.initial.get('tamano'):
            datos[formulario.add_prefix('tamano')] = formulario.initial['tamano'].pk
        if formulario.initial.get('confirmada'):
            datos[formulario.add_prefix('confirmada')] = 'on'
        gestion = filas.management_form
        for campo in gestion.fields:
            datos[gestion.add_prefix(campo)] = gestion.initial.get(campo, gestion[campo].value())
        for fila in filas:
            if fila.initial:
                datos[fila.add_prefix('insumo')] = fila.initial['insumo'].pk
                datos[fila.add_prefix('cantidad')] = fila.initial['cantidad']
    for opcion in respuesta.context['recetas']['opciones']:
        formulario = opcion['form']
        if formulario.initial.get('insumo'):
            datos[formulario.add_prefix('insumo')] = formulario.initial['insumo'].pk
        datos[formulario.add_prefix('cantidad')] = formulario.initial.get('cantidad') or 0
    return datos


class MedidasEstimadasTest(TestCase):
    def test_menu_trae_tamanos_empaques_y_recetas_estimadas(self):
        capuchino = Producto.objects.get(codigo='MC-CAPUCHINO')
        regular, mediano = (capuchino.variantes.get(nombre=n) for n in ('Personal', 'Mediano'))
        self.assertEqual((regular.tamano.capacidad_ml, mediano.tamano.capacidad_ml), (240, 355))
        self.assertFalse(regular.receta_confirmada)
        leche = lambda variante: variante.receta.get(insumo__nombre='Leche entera').cantidad
        self.assertEqual((leche(regular), leche(mediano)), (Decimal(160), Decimal(237)))
        self.assertTrue(EmpaqueTamano.objects.filter(tamano=regular.tamano, insumo__nombre='Vaso térmico 8 oz').exists())
        self.assertEqual(Insumo.objects.get(nombre='Leche entera').contenido_presentacion, 3785)
        self.assertEqual(set(Opcion.objects.filter(nombre='Avellana').values_list('insumo__nombre', flat=True)), {'Jarabe de avellana'})
        sin_receta = [p.nombre for p in Producto.objects.filter(activo=True).exclude(tipo='topping')
                      if not RecetaVariante.objects.filter(variante__producto=p).exists()]
        self.assertEqual(sin_receta, [])


class VentaConInventarioTest(TestCase):
    def setUp(self):
        preparar_caja_prueba()
        self.cajero = cliente('cajero', R.CAJA)
        self.admin = cliente('admin')
        self.capuchino = Producto.objects.get(codigo='MC-CAPUCHINO')
        self.regular = self.capuchino.variantes.get(nombre='Personal')

    def vender(self, cantidad=1):
        pedido = [{'producto': self.capuchino.pk, 'variante': self.regular.pk, 'cantidad': cantidad}]
        datos = {'token': str(uuid4()), 'pago': 'efectivo', 'pedido': pedido, 'total': 230 * cantidad}
        return self.cajero.post('/cobrar/', json.dumps(datos), content_type='application/json', **JSON)

    def contar(self, cliente_http, filas, **extra):
        datos = {'accion': 'conteo', **extra}
        for nombre, (paquetes, sueltas) in filas.items():
            insumo = Insumo.objects.get(nombre=nombre)
            datos[f'p{insumo.pk}'], datos[f'u{insumo.pk}'] = paquetes, sueltas
        return cliente_http.post('/gestion/?seccion=conteo', datos)

    def saldo(self, nombre):
        return StockLocal.objects.get(insumo__nombre=nombre, local_id=1).cantidad

    def test_no_se_vende_sin_inventario_y_la_venta_descuenta_ingredientes_y_empaque(self):
        respuesta = self.vender()
        self.assertEqual(respuesta.status_code, 409)
        self.assertIn('No hay inventario suficiente', respuesta.json()['error'])
        conteo = {'Café en grano': ('1', ''), 'Leche entera': ('2', '500'), 'Vaso térmico 8 oz': ('', '10'),
                  'Tapa para vaso térmico': ('', '10')}
        self.assertEqual(self.contar(self.admin, conteo).status_code, 302)
        self.assertEqual(self.saldo('Leche entera'), Decimal('8070'))
        self.assertEqual(MovimientoInventario.objects.filter(tipo='apertura').count(), 4)
        self.assertEqual(self.vender().status_code, 200)
        self.assertEqual((self.saldo('Café en grano'), self.saldo('Leche entera'), self.saldo('Vaso térmico 8 oz')),
                         (Decimal(991), Decimal(7910), Decimal(9)))
        self.assertEqual(self.vender(11).status_code, 409)

    def test_producto_sin_receta_no_se_vende_salvo_que_se_desactive_la_regla(self):
        self.contar(self.admin, {'Vaso térmico 8 oz': ('', '10'), 'Tapa para vaso térmico': ('', '10')})
        self.regular.receta.all().delete()
        EmpaqueTamano.objects.filter(tamano=self.regular.tamano).delete()
        respuesta = self.vender()
        self.assertIn('no tiene receta', respuesta.json()['error'])
        Configuracion.objects.update_or_create(pk=1, defaults={'exigir_receta': False})
        self.assertEqual(self.vender().status_code, 200)

    def test_modo_simple_vende_sin_stock_ni_receta_y_no_toca_el_inventario(self):
        Configuracion.objects.update_or_create(pk=1, defaults={'exigir_receta': False})
        self.assertEqual(self.vender(3).status_code, 200)
        self.assertFalse(MovimientoInventario.objects.exists())
        self.assertFalse(StockLocal.objects.filter(cantidad__lt=0).exists())

    def test_toppings_de_helado_se_cobran_por_porcion_solo_sobre_el_cupo(self):
        Configuracion.objects.update_or_create(pk=1, defaults={'exigir_receta': False})
        helado = Producto.objects.get(codigo='MC-HELADO-SUAVE')
        for nombre, cupo, base in [('Mediano', 5, 275), ('Grande', 6, 325), ('Extra grande', 8, 375)]:
            with self.subTest(nombre=nombre):
                variante = helado.variantes.get(nombre=nombre)
                pedido = [{'producto': helado.pk, 'variante': variante.pk, 'cantidad': 1, 'cantidad_toppings': cupo},
                          {'producto': helado.pk, 'variante': variante.pk, 'cantidad': 2, 'cantidad_toppings': cupo + 2}]
                token = str(uuid4())
                datos = {'token': token, 'pago': 'efectivo', 'pedido': pedido, 'total': base * 3 + 200}
                respuesta = self.cajero.post('/cobrar/', json.dumps(datos), content_type='application/json', **JSON)
                self.assertEqual(respuesta.status_code, 200, respuesta.content)
                venta = Venta.objects.get(token=token)
                incluida, extra = venta.detalles.order_by('pk')
                self.assertEqual(incluida.importe_centavos, base)
                self.assertEqual(extra.importe_centavos, 2 * (base + 100))
                self.assertEqual(extra.toppings, [{'nombre': f'{cupo} toppings incluidos', 'precio': 0},
                                                  {'nombre': 'Topping adicional', 'precio': 100, 'cantidad': 2}])
                self.assertContains(self.cajero.get(respuesta.json()['ride']), '2 × Topping adicional')

    def test_conteo_de_toppings_valida_el_producto_y_conserva_el_consumo_de_helado(self):
        helado = Producto.objects.get(codigo='MC-HELADO-SUAVE')
        variante = helado.variantes.get(nombre='Mediano')
        self.assertEqual(self.contar(self.admin, {'Helado de vainilla': ('', '500')}).status_code, 302)
        fila = {'producto': helado.pk, 'variante': variante.pk, 'cantidad': 1, 'cantidad_toppings': 3}

        def cobrar(**cambios):
            datos = {'token': str(uuid4()), 'pago': 'efectivo', 'pedido': [fila | cambios], 'total': 275}
            return self.cajero.post('/cobrar/', json.dumps(datos), content_type='application/json', **JSON)

        for invalido in (-1, 2.5, True, 100):
            self.assertEqual(cobrar(cantidad_toppings=invalido).status_code, 400)
        otro = cobrar(producto=self.capuchino.pk, variante=self.regular.pk)
        self.assertContains(otro, 'no admite una cantidad de toppings', status_code=409)
        self.assertEqual(cobrar().status_code, 200)
        self.assertEqual(self.saldo('Helado de vainilla'), 350)

    def test_activar_el_control_avisa_lo_pendiente_y_vuelve_a_validar_stock(self):
        Configuracion.objects.update_or_create(pk=1, defaults={'exigir_receta': False})
        self.regular.receta.all().delete()
        ajustes = {'negocio': 'MoccaCream', 'terminal': 'Caja principal', 'pago_predeterminado': 'efectivo',
                   'descuento_maximo': 10, 'exigir_receta': True}
        respuesta = self.admin.post('/ajustes/', json.dumps(ajustes), content_type='application/json', **JSON)
        self.assertEqual(respuesta.status_code, 200)
        pendientes = respuesta.json()['pendientes']
        self.assertIn('Capuchino · Personal', pendientes['sin_receta'])
        self.assertIn('Vaso térmico 8 oz', pendientes['sin_stock'])
        mediano = self.capuchino.variantes.get(nombre='Mediano')
        pedido = [{'producto': self.capuchino.pk, 'variante': mediano.pk, 'cantidad': 1}]
        datos = {'token': str(uuid4()), 'pago': 'efectivo', 'pedido': pedido, 'total': mediano.precio_centavos}
        venta = self.cajero.post('/cobrar/', json.dumps(datos), content_type='application/json', **JSON)
        self.assertIn('No hay inventario suficiente', venta.json()['error'])

    def test_conteo_inicial_y_posterior_reservados_a_administracion(self):
        self.assertEqual(self.contar(self.cajero, {'Hielo': ('1', '')}).status_code, 403)
        self.assertEqual(self.contar(self.admin, {'Hielo': ('1', '')}).status_code, 302)
        self.assertEqual(self.contar(self.cajero, {'Hielo': ('', '500')}).status_code, 403)
        self.assertEqual(self.contar(self.admin, {'Hielo': ('', '500')}).status_code, 302)
        self.assertEqual(self.saldo('Hielo'), 500)
        registro = RegistroAuditoria.objects.filter(accion='inventario.conteo').order_by('-pk').first()
        self.assertEqual(registro.operador.usuario, 'admin')

    def test_reposicion_en_presentaciones(self):
        leche = Insumo.objects.get(nombre='Leche entera')
        datos = {'operacion': 'entrada', 'cantidad': 2, 'minimo': 3785, 'en_presentaciones': True}
        respuesta = self.admin.post(f'/inventario/{leche.pk}/', json.dumps(datos), content_type='application/json', **JSON)
        self.assertEqual(respuesta.json()['existencia'], 7570)
        self.assertTrue(respuesta.json()['presentacion'])


class EditorRecetasTest(TestCase):
    def setUp(self):
        self.admin = cliente('admin')
        self.capuchino = Producto.objects.get(codigo='MC-CAPUCHINO')
        self.ruta = f'/gestion/?seccion=recetas&producto={self.capuchino.pk}'

    def test_solo_administracion_edita_recetas(self):
        self.assertEqual(cliente('cajero', R.CAJA).get(self.ruta).status_code, 403)
        self.assertContains(self.admin.get('/gestion/?seccion=recetas&filtro=estimadas'), 'Capuchino')

    def test_guardar_receta_confirmada_de_un_tamano(self):
        regular = self.capuchino.variantes.get(nombre='Personal')
        datos = datos_formulario(self.admin.get(self.ruta))
        leche = Insumo.objects.get(nombre='Leche entera')
        fila = next(clave for clave, valor in datos.items()
                    if clave.startswith(f'r{regular.pk}-') and clave.endswith('-insumo') and valor == leche.pk)
        datos[fila.replace('insumo', 'cantidad')] = '170'
        datos[f'v{regular.pk}-confirmada'] = 'on'
        self.assertEqual(self.admin.post(self.ruta, datos).status_code, 302)
        regular.refresh_from_db()
        self.assertTrue(regular.receta_confirmada)
        self.assertEqual(regular.receta.get(insumo=leche).cantidad, 170)
        self.assertTrue(RegistroAuditoria.objects.filter(accion='receta.editar').exists())

    def test_insumo_repetido_no_se_guarda(self):
        regular = self.capuchino.variantes.get(nombre='Personal')
        datos = datos_formulario(self.admin.get(self.ruta))
        leche = Insumo.objects.get(nombre='Leche entera')
        total = int(datos[f'r{regular.pk}-TOTAL_FORMS'])
        datos[f'r{regular.pk}-{total - 1}-insumo'] = leche.pk
        datos[f'r{regular.pk}-{total - 1}-cantidad'] = '10'
        self.assertContains(self.admin.post(self.ruta, datos), 'aparece dos veces')

    def test_escalar_desde_un_tamano_medido(self):
        regular, grande = (self.capuchino.variantes.get(nombre=n) for n in ('Personal', 'Grande'))
        regular.receta.filter(insumo__nombre='Leche entera').update(cantidad=200)
        self.assertEqual(self.admin.post(self.ruta, {'accion': 'escalar', 'origen': regular.pk}).status_code, 302)
        # 200 ml × 475 / 240 = 395,8 → 396 ml; el café (en gramos) también se escala.
        self.assertEqual(grande.receta.get(insumo__nombre='Leche entera').cantidad, 396)
        self.assertFalse(Variante.objects.get(pk=grande.pk).receta_confirmada)

    def test_editar_capacidad_y_empaque_de_un_tamano(self):
        tamano = Tamano.objects.get(linea='caliente', nombre='Personal')
        sorbete = Insumo.objects.get(nombre='Sorbete')
        datos = {'accion': 'tamano', 'linea': 'caliente', 'nombre': 'Personal', 'capacidad_ml': '250', 'onzas': '8.5',
                 'orden': 0, 'medida_confirmada': 'on', 'e-TOTAL_FORMS': 1, 'e-INITIAL_FORMS': 0,
                 'e-MIN_NUM_FORMS': 0, 'e-MAX_NUM_FORMS': 30, 'e-0-insumo': sorbete.pk, 'e-0-cantidad': '1'}
        respuesta = self.admin.post(f'/gestion/?seccion=recetas&vista=tamanos&tamano={tamano.pk}', datos)
        self.assertEqual(respuesta.status_code, 302)
        tamano.refresh_from_db()
        self.assertEqual((tamano.capacidad_ml, tamano.medida_confirmada), (250, True))
        self.assertEqual(list(tamano.empaques.values_list('insumo__nombre', flat=True)), ['Sorbete'])


class UnidadesEnterasTest(TestCase):
    """Vasos, tapas, sobres o porciones se cuentan en unidades: no se aceptan decimales en ningún formulario."""

    def setUp(self):
        preparar_caja_prueba()
        self.admin = cliente('admin')
        self.vaso = Insumo.objects.get(nombre='Vaso térmico 8 oz')

    def test_empaque_y_receta_rechazan_decimales_en_unidades(self):
        tamano = Tamano.objects.get(linea='caliente', nombre='Personal')
        datos = {'accion': 'tamano', 'linea': 'caliente', 'nombre': 'Personal', 'capacidad_ml': '240', 'onzas': '8', 'orden': 0,
                 'e-TOTAL_FORMS': 1, 'e-INITIAL_FORMS': 0, 'e-MIN_NUM_FORMS': 0, 'e-MAX_NUM_FORMS': 30,
                 'e-0-insumo': self.vaso.pk, 'e-0-cantidad': '1.5'}
        self.assertContains(self.admin.post(f'/gestion/?seccion=recetas&vista=tamanos&tamano={tamano.pk}', datos),
                            'se cuenta en unidades')
        self.assertEqual(tamano.empaques.get(insumo=self.vaso).cantidad, 1)
        capuchino = Producto.objects.get(codigo='MC-CAPUCHINO')
        ruta = f'/gestion/?seccion=recetas&producto={capuchino.pk}'
        datos = datos_formulario(self.admin.get(ruta))
        regular = capuchino.variantes.get(nombre='Personal')
        total = int(datos[f'r{regular.pk}-TOTAL_FORMS'])
        datos[f'r{regular.pk}-{total - 1}-insumo'] = Insumo.objects.get(nombre='Sorbete').pk
        datos[f'r{regular.pk}-{total - 1}-cantidad'] = '0.5'
        self.assertContains(self.admin.post(ruta, datos), 'se cuenta en unidades')

    def test_conteo_y_movimientos_rechazan_decimales_en_unidades(self):
        respuesta = self.admin.post('/gestion/?seccion=conteo', {'accion': 'conteo', f'u{self.vaso.pk}': '10.5'})
        self.assertContains(respuesta, 'se cuenta en unidades')
        self.assertFalse(StockLocal.objects.filter(insumo=self.vaso).exists())
        # 1,5 paquetes de 50 vasos = 75 vasos: válido porque el total es entero.
        self.assertEqual(self.admin.post('/gestion/?seccion=conteo', {'accion': 'conteo', f'p{self.vaso.pk}': '1.5'}).status_code, 302)
        datos = {'operacion': 'entrada', 'cantidad': 2.5, 'minimo': 10}
        respuesta = self.admin.post(f'/inventario/{self.vaso.pk}/', json.dumps(datos), content_type='application/json', **JSON)
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn('se cuenta en unidades', respuesta.json()['error'])
        datos = {'nombre': 'Cuchara', 'unidad': 'u', 'existencia': 3.5, 'minimo': 1}
        respuesta = self.admin.post('/inventario/', json.dumps(datos), content_type='application/json', **JSON)
        self.assertIn('se cuenta en unidades', respuesta.json()['error'])


class ListaEmpaquesTest(TestCase):
    def test_tamanos_solo_ofrecen_empaques(self):
        admin = cliente('admin')
        tamano = Tamano.objects.get(linea='fria', nombre='Personal')
        respuesta = admin.get(f'/gestion/?seccion=recetas&vista=tamanos&tamano={tamano.pk}')
        opciones = respuesta.context['recetas']['empaque'].forms[0].fields['insumo'].queryset
        self.assertIn(Insumo.objects.get(nombre='Sorbete'), opciones)
        self.assertNotIn(Insumo.objects.get(nombre='Jugo de limón'), opciones)


class PreciosEnDolaresTest(TestCase):
    def test_variante_se_edita_en_dolares_y_se_guarda_en_centavos(self):
        admin = cliente('admin')
        variante = Variante.objects.get(producto__codigo='MC-CAPUCHINO', nombre='Mediano')
        ruta = f'/gestion/?seccion=catalogos&recurso=variantes&editar={variante.pk}'
        self.assertContains(admin.get(ruta), 'value="3.20"')
        datos = {'accion': 'catalogo', 'producto': variante.producto_id, 'nombre': 'Mediano', 'tamano': variante.tamano_id,
                 'precio_centavos': '3.75', 'porcion_base': '0', 'max_sabores': 0, 'toppings_incluidos': 0, 'activo': 'on'}
        self.assertEqual(admin.post(ruta, datos).status_code, 302)
        variante.refresh_from_db()
        self.assertEqual(variante.precio_centavos, 375)


class BuscadoresTest(TestCase):
    def setUp(self):
        preparar_caja_prueba()
        self.admin = cliente('admin')

    def test_catalogo_busca_sin_tildes_y_la_paginacion_conserva_la_busqueda(self):
        respuesta = self.admin.get('/gestion/', {'seccion': 'catalogos', 'recurso': 'variantes', 'q': 'cafe leche'})
        filas = respuesta.context['catalogo']['filas']
        self.assertTrue(filas)
        self.assertTrue(all('Café con leche' in ' '.join(celdas) for _, celdas in filas))
        todas = self.admin.get('/gestion/', {'seccion': 'catalogos', 'recurso': 'variantes', 'q': 'nevado'})
        self.assertGreater(todas.context['catalogo']['pagina'].paginator.num_pages, 1)
        self.assertContains(todas, 'q=nevado')
        vacio = self.admin.get('/gestion/', {'seccion': 'catalogos', 'recurso': 'insumos', 'q': 'zzzz'})
        self.assertContains(vacio, 'No hay registros que coincidan')

    def test_buscadores_de_recetas_comprobantes_compras_y_auditoria(self):
        recetas = self.admin.get('/gestion/', {'seccion': 'recetas', 'q': 'matcha'})
        self.assertTrue(recetas.context['recetas']['filas'])
        self.assertTrue(all('matcha' in f['producto'].nombre.lower() for f in recetas.context['recetas']['filas']))
        datos = {'token': str(uuid4()), 'pago': 'efectivo', 'pedido': {'1': 1}, 'total': 150,
                 'comprador': {'modo': 'datos', 'tipo': '05', 'identificacion': '1712345678', 'nombre': 'Ana Pérez'}}
        venta = self.admin.post('/cobrar/', json.dumps(datos), content_type='application/json', **JSON).json()['venta']
        encontrados = self.admin.get('/gestion/', {'seccion': 'documentos', 'q': 'Ana'}).context['documentos']
        self.assertEqual([d.venta_id for d in encontrados], [venta])
        self.assertEqual(len(self.admin.get('/gestion/', {'seccion': 'documentos', 'q': 'Luis'}).context['documentos']), 0)
        self.assertEqual(self.admin.get('/gestion/', {'seccion': 'compras', 'q': 'x'}).status_code, 200)
        self.assertEqual(self.admin.get('/gestion/', {'seccion': 'conteo'}).status_code, 200)
        auditoria = self.admin.get('/gestion/', {'seccion': 'auditoria', 'q': 'ingresó'})
        self.assertTrue(all('ingresó' in r.descripcion for r in auditoria.context['auditoria']['pagina']))
