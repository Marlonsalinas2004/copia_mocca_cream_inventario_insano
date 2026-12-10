from django.db import migrations, models


def activar_tarjetas(apps, schema_editor):
    """El negocio cobra con tarjeta: crédito (código SRI 19) y débito (16) se registran por separado."""
    FormaPago = apps.get_model('caja', 'FormaPago')
    db = schema_editor.connection.alias
    FormaPago.objects.using(db).update_or_create(
        codigo='tarjeta', defaults={'codigo_sri': '19', 'nombre': 'Tarjeta de crédito', 'activa': True})
    FormaPago.objects.using(db).update_or_create(
        codigo='debito', defaults={'codigo_sri': '16', 'nombre': 'Tarjeta de débito', 'activa': True})


def desactivar_tarjetas(apps, schema_editor):
    FormaPago = apps.get_model('caja', 'FormaPago')
    db = schema_editor.connection.alias
    FormaPago.objects.using(db).filter(codigo='tarjeta').update(nombre='Tarjeta', activa=False)
    FormaPago.objects.using(db).filter(codigo='debito', pago__isnull=True).delete()


class Migration(migrations.Migration):
    dependencies = [('caja', '0020_firma_automatica_sri')]

    operations = [
        migrations.AlterField(
            model_name='venta',
            name='metodo_pago',
            field=models.CharField(choices=[('efectivo', 'Efectivo'), ('tarjeta', 'Tarjeta de crédito'),
                                            ('debito', 'Tarjeta de débito'), ('transferencia', 'Transferencia')],
                                   max_length=16),
        ),
        migrations.RunPython(activar_tarjetas, desactivar_tarjetas),
    ]
