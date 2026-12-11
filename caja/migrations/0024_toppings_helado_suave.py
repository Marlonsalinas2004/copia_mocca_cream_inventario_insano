from django.db import migrations


INCLUIDOS = {'Mediano': 5, 'Grande': 6, 'Extra grande': 8}


def configurar(apps, schema_editor):
    variantes = apps.get_model('caja', 'Variante').objects.using(schema_editor.connection.alias)
    for nombre, cantidad in INCLUIDOS.items():
        variantes.filter(producto__codigo='MC-HELADO-SUAVE', nombre__iexact=nombre).update(toppings_incluidos=cantidad)


class Migration(migrations.Migration):
    dependencies = [('caja', '0023_menu_final')]

    operations = [migrations.RunPython(configurar, migrations.RunPython.noop)]
