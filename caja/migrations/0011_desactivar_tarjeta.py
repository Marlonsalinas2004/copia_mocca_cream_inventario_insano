from django.db import migrations


def desactivar_tarjeta(apps, schema_editor):
    """El negocio no cobra con tarjeta. Se desactiva (no se borra) para conservar las ventas anteriores."""
    apps.get_model('caja', 'FormaPago').objects.filter(codigo='tarjeta').update(activa=False)
    apps.get_model('caja', 'Configuracion').objects.filter(pago_predeterminado='tarjeta').update(pago_predeterminado='efectivo')


def reactivar_tarjeta(apps, schema_editor):
    apps.get_model('caja', 'FormaPago').objects.filter(codigo='tarjeta').update(activa=True)


class Migration(migrations.Migration):
    dependencies = [('caja', '0010_permisos_y_auditoria')]
    operations = [migrations.RunPython(desactivar_tarjeta, reactivar_tarjeta)]
