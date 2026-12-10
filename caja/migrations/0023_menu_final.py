"""Menú final de MoccaCream (menu-curvas.pdf): tamaños Personal/Mediano/Grande, precios, helado suave y adiciones."""
from decimal import Decimal

from django.db import migrations

P, M, G = 'Personal', 'Mediano', 'Grande'
UNICO = 'Porción habitual'

# Precios en centavos por código de producto y nombre de variante.
PRECIOS = {
    # Bebidas calientes
    'MC-CAPUCHINO': {P: 230, M: 320, G: 380},
    'MC-MOCCA': {P: 240, M: 330, G: 395},
    'MC-AMERICANO': {P: 180, M: 235, G: 270},
    'MC-LATTE': {P: 230, M: 320, G: 399},
    'MC-CAFE-LECHE': {P: 195, M: 250, G: 300},
    'MC-CHOC-CALIENTE': {P: 225, M: 300, G: 399},
    'MC-MATCHA-CALIENTE': {M: 240, G: 330},
    'MC-TE': {M: 110, G: 145},
    'MC-ESPRESSO': {UNICO: 130},
    'MC-ESPRESSO-DOBLE': {UNICO: 210},
    'MC-CORTADO': {UNICO: 235},
    'MC-FLAT-WHITE': {UNICO: 275},
    # Bebidas frías
    'MC-ICE-LATTE': {P: 280, M: 350, G: 420},
    'MC-CHOC-FRIO': {M: 390, G: 465},
    'MC-BUBBLE-TEA': {P: 340, M: 380, G: 435},
    'MC-LIMONADA-CAFE': {P: 299, M: 325, G: 415},
    'MC-COLD-BREW': {P: 330, M: 390, G: 420},
    'MC-MATCHA': {P: 300, M: 400, G: 500},
    'MC-MATCHA-BERRY': {P: 399, M: 499, G: 599},
    'MC-MATCHA-MANGO': {P: 399, M: 499, G: 599},
    'MC-FRUPPE': {P: 330, M: 350, G: 425},
    # Nevados
    'MC-NEV-CAFE': {P: 270, M: 340, G: 400},
    'MC-NEV-CHOC': {P: 486, M: 551, G: 639},
    'MC-NEV-OREO': {P: 486, M: 551, G: 639},
    'MC-NEV-BROWNIE': {P: 486, M: 551, G: 639},
    'MC-NEV-AREQUIPE': {P: 300, M: 385, G: 450},
    'MC-NEV-MOCACHIP': {P: 300, M: 385, G: 450},
    'MC-NEV-MARACUYA': {P: 450, M: 510, G: 599},
    'MC-NEV-FRUTOS': {P: 450, M: 510, G: 599},
    'MC-NEV-MATCHA': {P: 450, M: 510, G: 599},
    'MC-NEV-CHOCOAVELLANA': {P: 486, M: 551, G: 639},
    'MC-NEV-MANGO': {P: 450, M: 510, G: 639},
    'MC-NEV-COCOLIMON': {P: 450, M: 510, G: 599},
    'MC-NEV-MILO': {P: 486, M: 551, G: 639},
    # Postres
    'MC-TORTA-CHOC': {UNICO: 280},
    'MC-TRES-LECHES': {UNICO: 350},
    'MC-TIRAMISU': {UNICO: 400},
    'MC-CHEESE-FRUTOS': {UNICO: 350},
    'MC-VOLTEADO': {UNICO: 280},
    'MC-CHEESE-MARACUYA': {UNICO: 280},
    'MC-CAKE-VAINILLA': {UNICO: 280},
    'MC-CAKE-MARMOL': {UNICO: 280},
    'MC-RED-VELVET': {UNICO: 280},
    'MC-TORTA-ZANAHORIA': {UNICO: 280},
    # Sándwiches
    'MC-SAND-POLLO': {UNICO: 475},
    'MC-SAND-AMERICANO': {UNICO: 525},
    'MC-SAND-ITALIANO': {UNICO: 500},
}

# (tamaño, precio, gramos de helado estimados: receta sin confirmar, el negocio la ajusta en Recetas y medidas)
HELADO = [('Mediano', 275, 150), ('Grande', 325, 200), ('Extra grande', 375, 250)]
RETIRADOS = ['MC-ARMA-CAPUCHINO', 'MC-ARMA-ICE-LATTE']  # El menú final los reemplaza por las adiciones.
# Adiciones de "Personaliza tu bebida": +1,00 cada una. (nombre, insumo, consumo por adición)
ADICIONES = [('Vainilla', 'Jarabe de vainilla', 15), ('Caramelo', 'Jarabe de caramelo', 15),
             ('Almendras', 'Jarabe de almendras', 15), ('Avellana', 'Jarabe de avellana', 15),
             ('Chocolate', 'Jarabe de chocolate', 15), ('Coco', 'Jarabe de coco', 15),
             ('Crema chantilly', 'Crema batida', 20)]
CATEGORIAS_CON_ADICIONES = ['Bebidas calientes', 'Bebidas frías']


def aplicar(apps, schema_editor):
    db = schema_editor.connection.alias
    tabla = lambda nombre: apps.get_model('caja', nombre).objects.using(db)
    Producto, Variante = tabla('Producto'), tabla('Variante')

    # El menú llama "Personal" al tamaño más pequeño.
    tabla('Tamano').filter(nombre='Regular').update(nombre=P)
    Variante.filter(producto__codigo__startswith='MC-', nombre='Regular').update(nombre=P)

    for codigo, precios in PRECIOS.items():
        producto = Producto.filter(codigo=codigo).first()
        if producto is None:
            continue
        for nombre, precio in precios.items():
            Variante.filter(producto=producto, nombre=nombre).update(precio_centavos=precio, activo=True)
        principal = Variante.filter(producto=producto, principal=True).first()
        if principal:
            Producto.filter(pk=producto.pk).update(precio_centavos=principal.precio_centavos)

    helado = Producto.filter(codigo='MC-HELADO-SUAVE').first()
    if helado is not None:
        existentes = list(Variante.filter(producto=helado).order_by('-principal', 'pk'))
        base = tabla('Insumo').filter(empresa_id=helado.empresa_id, nombre='Helado de vainilla').first()
        for indice, (nombre, precio, gramos) in enumerate(HELADO):
            variante = next((v for v in existentes if v.nombre == nombre), None)
            if variante is None and indice == 0 and existentes and existentes[0].nombre == UNICO:
                variante = existentes[0]  # La porción única pasa a ser el tamaño mediano.
            if variante is None:
                variante = Variante.model(producto=helado)
            variante.nombre, variante.precio_centavos, variante.activo = nombre, precio, True
            variante.principal = indice == 0
            variante.save(using=db)
            if base is not None and not tabla('RecetaVariante').filter(variante=variante).exists():
                tabla('RecetaVariante').create(variante=variante, insumo=base, cantidad=Decimal(gramos))
        Producto.filter(pk=helado.pk).update(activo=True, precio_centavos=HELADO[0][1])

    Producto.filter(codigo__in=RETIRADOS).update(activo=False)

    referencia = Producto.filter(codigo='MC-CAPUCHINO').first()
    if referencia is None:
        return
    grupo, _ = tabla('GrupoOpciones').get_or_create(
        empresa_id=referencia.empresa_id, nombre='Adiciones',
        defaults={'tipo_consumo': 'fijo', 'min_seleccion': 0, 'max_seleccion': len(ADICIONES)})
    for nombre, insumo_nombre, consumo in ADICIONES:
        insumo = tabla('Insumo').filter(empresa_id=referencia.empresa_id, nombre=insumo_nombre).first()
        tabla('Opcion').update_or_create(grupo=grupo, nombre=nombre, defaults={
            'precio_extra': 100, 'activo': True, 'insumo': insumo,
            'cantidad_consumo': Decimal(consumo) if insumo else Decimal(0)})
    bebidas = Producto.filter(empresa_id=referencia.empresa_id, activo=True, familia__nombre__in=CATEGORIAS_CON_ADICIONES)
    for producto in bebidas:
        tabla('ProductoGrupo').get_or_create(producto=producto, grupo=grupo)


class Migration(migrations.Migration):
    dependencies = [('caja', '0022_correo_operador')]

    operations = [migrations.RunPython(aplicar, migrations.RunPython.noop)]
