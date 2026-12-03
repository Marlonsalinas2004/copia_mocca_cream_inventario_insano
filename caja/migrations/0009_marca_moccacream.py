from django.db import migrations, models


def cambiar_marca(apps, schema_editor, anterior, nueva):
    db = schema_editor.connection.alias
    configuraciones = apps.get_model('caja', 'Configuracion').objects.using(db)
    configuraciones.filter(pk=1, negocio=anterior).update(negocio=nueva)

    empresas = apps.get_model('caja', 'Empresa').objects.using(db)
    demo = empresas.filter(ruc='0000000000000')
    demo.filter(nombre_comercial=anterior).update(nombre_comercial=nueva)
    demo.filter(razon_social=anterior).update(razon_social=nueva)


def actualizar_marca(apps, schema_editor):
    cambiar_marca(apps, schema_editor, 'Nube de Azúcar', 'MoccaCream')


def restaurar_marca(apps, schema_editor):
    cambiar_marca(apps, schema_editor, 'MoccaCream', 'Nube de Azúcar')


class Migration(migrations.Migration):
    dependencies = [('caja', '0008_finanzas_diarias')]

    operations = [
        migrations.AlterField(
            model_name='configuracion',
            name='negocio',
            field=models.CharField(default='MoccaCream', max_length=80),
        ),
        migrations.RunPython(actualizar_marca, restaurar_marca),
    ]
