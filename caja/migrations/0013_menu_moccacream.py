from django.db import migrations, models


# Precios en centavos, en el orden Regular, Mediano, Grande.
HELADO = (('HELADO-SUAVE', 'Helado suave', 0),)
CALIENTES = (
    ('CAPUCHINO', 'Capuchino', (320, 360, 380)),
    ('MOCCA', 'Mocca', (315, 340, 395)),
    ('AMERICANO', 'Americano', (180, 215, 270)),
    ('LATTE', 'Latte', (299, 360, 399)),
    ('CAFE-LECHE', 'Café con leche', (255, 280, 300)),
    ('CHOC-CALIENTE', 'Chocolate caliente', (315, 350, 399)),
    ('MATCHA-CALIENTE', 'Matcha caliente', (None, 350, 399)),
    ('TE', 'Té / aromática', (None, 199, 225)),
    ('ESPRESSO', 'Espresso simple', 180),
    ('ESPRESSO-DOBLE', 'Espresso doble', 220),
    ('CORTADO', 'Cortado', 220),
    ('FLAT-WHITE', 'Flat white', 275),
    ('ARMA-CAPUCHINO', 'Arma tu capuchino', (320, 360, 380)),
)
FRIAS = (
    ('ICE-LATTE', 'Ice latte', (360, 399, 450)),
    ('CHOC-FRIO', 'Chocolate frío', (None, 350, 420)),
    ('BUBBLE-TEA', 'Bubble tea de mora azul', (340, 380, 435)),
    ('LIMONADA-CAFE', 'Limonada de café', (299, 325, 415)),
    ('COLD-BREW', 'Cold brew', (330, 390, 420)),
    ('MATCHA', 'Matcha', (360, 399, 499)),
    ('MATCHA-BERRY', 'Matcha berry', (399, 499, 599)),
    ('MATCHA-MANGO', 'Matcha mango', (399, 499, 599)),
    ('FRUPPE', 'Fruppé', (330, 350, 425)),
    ('ARMA-ICE-LATTE', 'Arma tu ice latte', (360, 399, 450)),
)
NEVADOS_CAFE = (
    ('NEV-CAFE', 'Nevado de café', (450, 510, 599)),
    ('NEV-CHOC', 'Nevado de chocolate', (486, 551, 639)),
    ('NEV-OREO', 'Nevado de Oreo', (486, 551, 639)),
    ('NEV-BROWNIE', 'Nevado de brownie', (486, 551, 639)),
    ('NEV-AREQUIPE', 'Nevado de arequipe', (486, 551, 639)),
    ('NEV-MOCACHIP', 'Nevado de Mocachip', (486, 551, 639)),
)
NEVADOS_LECHE = (
    ('NEV-MARACUYA', 'Nevado de maracuyá', (450, 510, 599)),
    ('NEV-FRUTOS', 'Nevado de frutos rojos', (450, 510, 599)),
    ('NEV-MATCHA', 'Nevado de matcha', (450, 510, 599)),
    ('NEV-CHOCOAVELLANA', 'Nevado de chocoavellana', (486, 551, 639)),
    ('NEV-MANGO', 'Nevado de mango', (450, 510, 639)),
    ('NEV-COCOLIMON', 'Nevado de cocolimón', (450, 510, 599)),
    ('NEV-MILO', 'Nevado de Milo', (486, 551, 639)),
)
POSTRES = (
    ('TORTA-CHOC', 'Torta mojada de chocolate', 280),
    ('TRES-LECHES', 'Tres leches', 350),
    ('TIRAMISU', 'Tiramisú', 400),
    ('CHEESE-FRUTOS', 'Cheesecake de frutos rojos', 350),
    ('VOLTEADO', 'Volteado de piña', 280),
    ('CHEESE-MARACUYA', 'Cheesecake de maracuyá', 280),
    ('CAKE-VAINILLA', 'Cake de vainilla', 280),
    ('CAKE-MARMOL', 'Cake marmoleado', 280),
    ('RED-VELVET', 'Torta red velvet', 280),
    ('TORTA-ZANAHORIA', 'Torta de zanahoria, coco y piña', 280),
)
SANDWICHES = (
    ('SAND-POLLO', 'Sándwich de pollo', 475),
    ('SAND-AMERICANO', 'Sándwich americano', 525),
    ('SAND-ITALIANO', 'Sándwich italiano', 500),
)
GRUPOS = {
    'ARMA-CAPUCHINO': ('Sabores de capuchino', 3, 100, ('Avellana', 'Almendras', 'Vainilla', 'Caramelo')),
    'ARMA-ICE-LATTE': ('Sabores de ice latte', 3, 100, ('Chocolate', 'Vainilla', 'Caramelo', 'Almendras', 'Avellana', 'Coco')),
    'FRUPPE': ('Sabor de Fruppé', 1, 0, ('Mora', 'Mango', 'Maracuyá', 'Naranjilla')),
}
ANTERIORES = {
    'P0001': 'Vainilla', 'P0002': 'Chocolate', 'P0003': 'Fresa', 'P0004': 'Copa mixta',
    'P0005': 'Maracuyá', 'P0006': 'Copa de chocolate', 'P0007': 'Batido de vainilla',
    'P0008': 'Batido de chocolate', 'P0009': 'Batido de fresa', 'P0010': 'Café americano',
    'P0011': 'Capuchino', 'P0012': 'Chocolate caliente', 'DEMO-COPA': 'Copa a tu gusto',
}


def cargar_menu(apps, schema_editor):
    db = schema_editor.connection.alias
    empresas = apps.get_model('caja', 'Empresa').objects.using(db)
    marca = models.Q(nombre_comercial__iexact='MoccaCream') | models.Q(razon_social__iexact='MoccaCream')
    empresa = empresas.filter(marca).first() or empresas.filter(ruc='0000000000000').first()
    if empresa is None:
        return
    categorias = apps.get_model('caja', 'Categoria').objects.using(db)
    productos = apps.get_model('caja', 'Producto').objects.using(db)
    variantes = apps.get_model('caja', 'Variante').objects.using(db)
    grupos = apps.get_model('caja', 'GrupoOpciones').objects.using(db)
    enlaces = apps.get_model('caja', 'ProductoGrupo').objects.using(db)
    opciones = apps.get_model('caja', 'Opcion').objects.using(db)
    tarifa = apps.get_model('caja', 'TarifaIVA').objects.using(db).filter(codigo_sri='0').first()
    for codigo, nombre in ANTERIORES.items():
        productos.filter(empresa=empresa, codigo=codigo, nombre=nombre).update(visible_en_menu=False)

    for orden, categoria, secciones in (
        (10, 'Helado suave', (('', HELADO),)),
        (20, 'Bebidas calientes', (('', CALIENTES),)),
        (30, 'Bebidas frías', (('', FRIAS),)),
        (40, 'Nevados', (('Base de café', NEVADOS_CAFE), ('Base de leche y agua', NEVADOS_LECHE))),
        (50, 'Postres', (('', POSTRES),)),
        (60, 'Sándwiches', (('', SANDWICHES),)),
    ):
        familia, _ = categorias.get_or_create(empresa=empresa, nombre=categoria)
        categorias.filter(pk=familia.pk).update(orden=orden)
        for subcategoria, filas in secciones:
            for codigo, nombre, precios in filas:
                if isinstance(precios, int):
                    presentaciones = [('Porción habitual', precios)]
                else:
                    presentaciones = [(tamano, precio) for tamano, precio in zip(
                        ('Regular', 'Mediano', 'Grande'), precios, strict=True) if precio is not None]
                base = presentaciones[0][1]
                producto, creado = productos.get_or_create(empresa=empresa, codigo=f'MC-{codigo}', defaults={
                    'nombre': nombre, 'categoria': categoria, 'familia': familia, 'subcategoria': subcategoria,
                    'precio_centavos': base, 'activo': bool(base), 'tarifa': tarifa,
                })
                if not creado:
                    continue
                grupo = GRUPOS.get(codigo)
                for indice, (tamano, precio) in enumerate(presentaciones):
                    variantes.create(producto=producto, nombre=tamano, precio_centavos=precio,
                                     principal=indice == 0, toppings_incluidos=int(bool(grupo and grupo[2])))
                if grupo:
                    nombre_grupo, maximo, extra, sabores = grupo
                    grupo_menu, _ = grupos.get_or_create(empresa=empresa, nombre=nombre_grupo,
                                                        defaults={'min_seleccion': 1, 'max_seleccion': maximo})
                    enlaces.create(producto=producto, grupo=grupo_menu)
                    for sabor in sabores:
                        opciones.get_or_create(grupo=grupo_menu, nombre=sabor, defaults={'precio_extra': extra})


class Migration(migrations.Migration):
    dependencies = [('caja', '0012_clientes_y_aviso_privacidad')]
    operations = [
        migrations.AddField('producto', 'visible_en_menu', models.BooleanField(default=True)),
        migrations.AddField('producto', 'subcategoria', models.CharField(blank=True, max_length=40)),
        migrations.RunPython(cargar_menu, migrations.RunPython.noop),
    ]
