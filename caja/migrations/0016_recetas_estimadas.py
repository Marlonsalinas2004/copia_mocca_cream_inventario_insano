"""Carga medidas ESTIMADAS para el menú de MoccaCream.

Todo queda marcado como «medidas estimadas» y se corrige desde Gestión → Recetas y medidas.
Solo completa lo que está vacío: no modifica recetas, tamaños ni insumos que ya existan.
"""
from decimal import Decimal

from django.db import migrations

# Capacidad estimada de cada tamaño: (nombre, ml, onzas). Se corrige en Gestión → Recetas y medidas → Tamaños.
TAMANOS = {
    'caliente': [('Regular', 240, 8), ('Mediano', 355, 12), ('Grande', 475, 16)],
    'fria': [('Regular', 355, 12), ('Mediano', 475, 16), ('Grande', 590, 20)],
}

# nombre: (unidad, tipo, presentación de compra, cantidad por presentación, stock mínimo)
ING, EMP, POR = 'Ingrediente', 'Empaque', 'Porción preparada'
INSUMOS = {
    'Café en grano': ('g', ING, 'Funda 1 kg', 1000, 500),
    'Leche entera': ('ml', ING, 'Galón', 3785, 3785),
    'Chocolate en polvo': ('g', ING, 'Funda 1 kg', 1000, 300),
    'Matcha en polvo': ('g', ING, 'Funda 100 g', 100, 30),
    'Té o aromática': ('u', ING, 'Caja de 25 sobres', 25, 10),
    'Jarabe de vainilla': ('ml', ING, 'Botella 750 ml', 750, 150),
    'Jarabe de caramelo': ('ml', ING, 'Botella 750 ml', 750, 150),
    'Jarabe de avellana': ('ml', ING, 'Botella 750 ml', 750, 150),
    'Jarabe de almendras': ('ml', ING, 'Botella 750 ml', 750, 150),
    'Jarabe de chocolate': ('ml', ING, 'Botella 750 ml', 750, 150),
    'Jarabe de coco': ('ml', ING, 'Botella 750 ml', 750, 150),
    'Jarabe de mora azul': ('ml', ING, 'Botella 750 ml', 750, 150),
    'Perlas de tapioca': ('g', ING, 'Funda 1 kg', 1000, 200),
    'Jugo de limón': ('ml', ING, 'Litro', 1000, 200),
    'Hielo': ('g', ING, 'Funda 2 kg', 2000, 2000),
    'Pulpa de mora': ('g', ING, 'Funda 500 g', 500, 200),
    'Pulpa de mango': ('g', ING, 'Funda 500 g', 500, 200),
    'Pulpa de maracuyá': ('g', ING, 'Funda 500 g', 500, 200),
    'Pulpa de naranjilla': ('g', ING, 'Funda 500 g', 500, 200),
    'Pulpa de frutos rojos': ('g', ING, 'Funda 500 g', 500, 200),
    'Helado de vainilla': ('g', ING, 'Balde 2,5 kg', 2500, 1000),
    'Crema batida': ('g', ING, 'Envase 1 kg', 1000, 200),
    'Galleta Oreo': ('u', ING, 'Paquete de 36', 36, 12),
    'Brownie': ('g', ING, 'Bandeja 1 kg', 1000, 200),
    'Arequipe': ('g', ING, 'Frasco 500 g', 500, 150),
    'Chips de chocolate': ('g', ING, 'Funda 500 g', 500, 100),
    'Crema de chocoavellana': ('g', ING, 'Frasco 750 g', 750, 150),
    'Crema de coco': ('ml', ING, 'Lata 400 ml', 400, 100),
    'Milo': ('g', ING, 'Lata 400 g', 400, 100),
    'Pan de sándwich': ('u', ING, 'Funda de 10', 10, 6),
    'Pollo cocido': ('g', ING, 'Kilo', 1000, 300),
    'Jamón': ('g', ING, 'Kilo', 1000, 200),
    'Queso': ('g', ING, 'Kilo', 1000, 200),
    'Salami': ('g', ING, 'Kilo', 1000, 200),
    'Lechuga': ('g', ING, 'Unidad', 300, 100),
    'Tomate': ('g', ING, 'Kilo', 1000, 200),
    'Mayonesa': ('g', ING, 'Frasco 1 kg', 1000, 100),
    'Vaso térmico 8 oz': ('u', EMP, 'Paquete de 50', 50, 25),
    'Vaso térmico 12 oz': ('u', EMP, 'Paquete de 50', 50, 25),
    'Vaso térmico 16 oz': ('u', EMP, 'Paquete de 50', 50, 25),
    'Tapa para vaso térmico': ('u', EMP, 'Paquete de 100', 100, 50),
    'Vaso plástico 12 oz': ('u', EMP, 'Paquete de 50', 50, 25),
    'Vaso plástico 16 oz': ('u', EMP, 'Paquete de 50', 50, 25),
    'Vaso plástico 20 oz': ('u', EMP, 'Paquete de 50', 50, 25),
    'Tapa domo': ('u', EMP, 'Paquete de 100', 100, 50),
    'Sorbete': ('u', EMP, 'Paquete de 100', 100, 50),
    'Sorbete ancho': ('u', EMP, 'Paquete de 100', 100, 30),
    'Contenedor de postre': ('u', EMP, 'Paquete de 50', 50, 20),
    'Envoltura de sándwich': ('u', EMP, 'Paquete de 100', 100, 20),
}
POSTRES = {
    'MC-TORTA-CHOC': 'Porción de torta mojada de chocolate', 'MC-TRES-LECHES': 'Porción de tres leches',
    'MC-TIRAMISU': 'Porción de tiramisú', 'MC-CHEESE-FRUTOS': 'Porción de cheesecake de frutos rojos',
    'MC-VOLTEADO': 'Porción de volteado de piña', 'MC-CHEESE-MARACUYA': 'Porción de cheesecake de maracuyá',
    'MC-CAKE-VAINILLA': 'Porción de cake de vainilla', 'MC-CAKE-MARMOL': 'Porción de cake marmoleado',
    'MC-RED-VELVET': 'Porción de torta red velvet', 'MC-TORTA-ZANAHORIA': 'Porción de torta de zanahoria, coco y piña',
}
for nombre in POSTRES.values():
    INSUMOS[nombre] = ('u', POR, 'Torta entera', 12, 3)

EMPAQUES = {
    ('caliente', 'Regular'): {'Vaso térmico 8 oz': 1, 'Tapa para vaso térmico': 1},
    ('caliente', 'Mediano'): {'Vaso térmico 12 oz': 1, 'Tapa para vaso térmico': 1},
    ('caliente', 'Grande'): {'Vaso térmico 16 oz': 1, 'Tapa para vaso térmico': 1},
    ('fria', 'Regular'): {'Vaso plástico 12 oz': 1, 'Tapa domo': 1},
    ('fria', 'Mediano'): {'Vaso plástico 16 oz': 1, 'Tapa domo': 1},
    ('fria', 'Grande'): {'Vaso plástico 20 oz': 1, 'Tapa domo': 1},
}

# Receta del tamaño Regular. Un número se escala según la capacidad del vaso de cada tamaño;
# una tupla (Regular, Mediano, Grande) fija la cantidad de cada tamaño (por ejemplo, shots de café o unidades).
CAFE_CALIENTE = (9, 18, 18)
CAFE_FRIO = (18, 18, 27)
SORBETE = {'Sorbete': (1, 1, 1)}
NEVADO = {'Helado de vainilla': 150, 'Leche entera': 150, 'Crema batida': 20, **SORBETE}
RECETAS = {
    'MC-CAPUCHINO': {'Café en grano': CAFE_CALIENTE, 'Leche entera': 160},
    'MC-ARMA-CAPUCHINO': {'Café en grano': CAFE_CALIENTE, 'Leche entera': 160},
    'MC-MOCCA': {'Café en grano': CAFE_CALIENTE, 'Leche entera': 150, 'Chocolate en polvo': 15},
    'MC-AMERICANO': {'Café en grano': CAFE_CALIENTE},
    'MC-LATTE': {'Café en grano': CAFE_CALIENTE, 'Leche entera': 180},
    'MC-CAFE-LECHE': {'Café en grano': CAFE_CALIENTE, 'Leche entera': 120},
    'MC-CHOC-CALIENTE': {'Chocolate en polvo': 25, 'Leche entera': 200},
    'MC-MATCHA-CALIENTE': {'Matcha en polvo': 3, 'Leche entera': 200},
    'MC-TE': {'Té o aromática': (1, 1, 1)},
    'MC-ESPRESSO': {'Café en grano': 9},
    'MC-ESPRESSO-DOBLE': {'Café en grano': 18},
    'MC-CORTADO': {'Café en grano': 18, 'Leche entera': 40},
    'MC-FLAT-WHITE': {'Café en grano': 18, 'Leche entera': 120},
    'MC-ICE-LATTE': {'Café en grano': CAFE_FRIO, 'Leche entera': 200, 'Hielo': 150, **SORBETE},
    'MC-ARMA-ICE-LATTE': {'Café en grano': CAFE_FRIO, 'Leche entera': 200, 'Hielo': 150, **SORBETE},
    'MC-CHOC-FRIO': {'Chocolate en polvo': 30, 'Leche entera': 220, 'Hielo': 150, **SORBETE},
    'MC-BUBBLE-TEA': {'Perlas de tapioca': 50, 'Jarabe de mora azul': 30, 'Leche entera': 180, 'Hielo': 120,
                      'Sorbete ancho': (1, 1, 1)},
    'MC-LIMONADA-CAFE': {'Café en grano': CAFE_FRIO, 'Jugo de limón': 30, 'Hielo': 200, **SORBETE},
    'MC-COLD-BREW': {'Café en grano': (20, 27, 34), 'Hielo': 150, **SORBETE},
    'MC-MATCHA': {'Matcha en polvo': 4, 'Leche entera': 220, 'Hielo': 150, **SORBETE},
    'MC-MATCHA-BERRY': {'Matcha en polvo': 4, 'Leche entera': 180, 'Pulpa de frutos rojos': 60, 'Hielo': 150, **SORBETE},
    'MC-MATCHA-MANGO': {'Matcha en polvo': 4, 'Leche entera': 180, 'Pulpa de mango': 60, 'Hielo': 150, **SORBETE},
    'MC-FRUPPE': {'Helado de vainilla': 60, 'Leche entera': 120, 'Hielo': 150, **SORBETE},
    'MC-NEV-CAFE': {**NEVADO, 'Café en grano': CAFE_FRIO},
    'MC-NEV-CHOC': {**NEVADO, 'Chocolate en polvo': 25},
    'MC-NEV-OREO': {**NEVADO, 'Galleta Oreo': (2, 3, 4)},
    'MC-NEV-BROWNIE': {**NEVADO, 'Brownie': 50},
    'MC-NEV-AREQUIPE': {**NEVADO, 'Arequipe': 40},
    'MC-NEV-MOCACHIP': {**NEVADO, 'Café en grano': CAFE_FRIO, 'Chips de chocolate': 25},
    'MC-NEV-MARACUYA': {**NEVADO, 'Pulpa de maracuyá': 80},
    'MC-NEV-FRUTOS': {**NEVADO, 'Pulpa de frutos rojos': 80},
    'MC-NEV-MATCHA': {**NEVADO, 'Matcha en polvo': 4},
    'MC-NEV-CHOCOAVELLANA': {**NEVADO, 'Crema de chocoavellana': 40},
    'MC-NEV-MANGO': {**NEVADO, 'Pulpa de mango': 80},
    'MC-NEV-COCOLIMON': {**NEVADO, 'Crema de coco': 50, 'Jugo de limón': 20},
    'MC-NEV-MILO': {**NEVADO, 'Milo': 30},
    'MC-SAND-POLLO': {'Pan de sándwich': 2, 'Pollo cocido': 100, 'Mayonesa': 15, 'Lechuga': 15, 'Tomate': 30,
                      'Envoltura de sándwich': 1},
    'MC-SAND-AMERICANO': {'Pan de sándwich': 2, 'Jamón': 60, 'Queso': 40, 'Mayonesa': 15, 'Lechuga': 15, 'Tomate': 30,
                          'Envoltura de sándwich': 1},
    'MC-SAND-ITALIANO': {'Pan de sándwich': 2, 'Salami': 60, 'Queso': 40, 'Tomate': 30, 'Envoltura de sándwich': 1},
}
for codigo, porcion in POSTRES.items():
    RECETAS[codigo] = {porcion: 1, 'Contenedor de postre': 1}

# Consumo de cada sabor o extra elegido (grupo, opción): (insumo, cantidad).
OPCIONES = {
    'Avellana': ('Jarabe de avellana', 15), 'Almendras': ('Jarabe de almendras', 15),
    'Vainilla': ('Jarabe de vainilla', 15), 'Caramelo': ('Jarabe de caramelo', 15),
    'Chocolate': ('Jarabe de chocolate', 15), 'Coco': ('Jarabe de coco', 15),
    'Mora': ('Pulpa de mora', 100), 'Mango': ('Pulpa de mango', 100),
    'Maracuyá': ('Pulpa de maracuyá', 100), 'Naranjilla': ('Pulpa de naranjilla', 100),
}
LINEA_POR_CATEGORIA = {'Bebidas calientes': 'caliente', 'Bebidas frías': 'fria', 'Nevados': 'fria'}
ORDEN = {'Regular': 0, 'Mediano': 1, 'Grande': 2}


def cargar(apps, schema_editor):
    db = schema_editor.connection.alias

    def tabla(nombre):
        return apps.get_model('caja', nombre).objects.using(db)

    empresa = tabla('Empresa').filter(producto__codigo__startswith='MC-').distinct().first()
    if empresa is None:
        return
    unidades = {u.abreviatura: u for u in tabla('UnidadMedida').all()}
    insumos = {}
    for nombre, (unidad, tipo, presentacion, contenido, minimo) in INSUMOS.items():
        insumo, creado = tabla('Insumo').get_or_create(empresa=empresa, nombre=nombre, defaults={
            'unidad': unidad, 'medida': unidades[unidad], 'tipo': tipo, 'presentacion': presentacion,
            'contenido_presentacion': Decimal(contenido), 'minimo': Decimal(minimo)})
        insumos[nombre] = insumo

    tamanos = {}
    for linea, filas in TAMANOS.items():
        for nombre, ml, oz in filas:
            tamano, creado = tabla('Tamano').get_or_create(empresa=empresa, linea=linea, nombre=nombre, defaults={
                'capacidad_ml': Decimal(ml), 'onzas': Decimal(oz), 'orden': ORDEN[nombre]})
            tamanos[linea, nombre] = tamano
            if creado:
                for insumo, cantidad in EMPAQUES[linea, nombre].items():
                    tabla('EmpaqueTamano').create(tamano=tamano, insumo=insumos[insumo], cantidad=Decimal(cantidad))

    for producto in tabla('Producto').filter(empresa=empresa, codigo__in=RECETAS).select_related('familia'):
        linea = LINEA_POR_CATEGORIA.get(producto.familia.nombre if producto.familia else '')
        base = TAMANOS.get(linea, [('Regular', 1, 0)])[0][1]
        for variante in tabla('Variante').filter(producto=producto):
            tamano = tamanos.get((linea, variante.nombre))
            if tamano and variante.tamano_id is None:
                variante.tamano = tamano
                variante.save(update_fields=['tamano'])
            if tabla('RecetaVariante').filter(variante=variante).exists() or tabla('IngredienteProducto').filter(producto=producto).exists():
                continue
            indice = ORDEN.get(variante.nombre, 0)
            factor = Decimal(tamano.capacidad_ml) / base if tamano else 1
            for nombre, cantidad in RECETAS[producto.codigo].items():
                valor = Decimal(cantidad[indice]) if isinstance(cantidad, tuple) else (Decimal(cantidad) * factor).quantize(Decimal('1'))
                tabla('RecetaVariante').create(variante=variante, insumo=insumos[nombre], cantidad=valor)

    for opcion in tabla('Opcion').filter(grupo__empresa=empresa, insumo__isnull=True, producto_extra__isnull=True):
        if opcion.nombre in OPCIONES:
            insumo, cantidad = OPCIONES[opcion.nombre]
            opcion.insumo = insumos[insumo]
            opcion.cantidad_consumo = Decimal(cantidad)
            opcion.save(update_fields=['insumo', 'cantidad_consumo'])


class Migration(migrations.Migration):
    dependencies = [('caja', '0015_tamanos_y_presentaciones')]
    operations = [migrations.RunPython(cargar, migrations.RunPython.noop)]
