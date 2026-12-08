from django.db import migrations, models


def retirar_roles_anteriores(apps, schema_editor):
    base = schema_editor.connection.alias
    operadores = apps.get_model('caja', 'Operador').objects.using(base)
    bitacora = apps.get_model('caja', 'RegistroAuditoria').objects.using(base)
    anteriores = operadores.exclude(rol__in=['admin', 'caja'])
    bitacora.bulk_create([
        bitacora.model(
            accion='operador.rol_retirado',
            descripcion=f'Se retiró el rol anterior de {operador.usuario}. La cuenta queda inactiva con rol Caja.',
            operador_id=operador.pk, empresa_id=operador.empresa_id, local_id=operador.local_id,
            datos={'rol_anterior': operador.rol, 'activo_anterior': operador.activo},
        )
        for operador in anteriores
    ])
    anteriores.update(rol='caja', activo=False, version_sesion=models.F('version_sesion') + 1)


class Migration(migrations.Migration):
    dependencies = [('caja', '0017_foto_producto')]
    operations = [
        migrations.RunPython(retirar_roles_anteriores, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='operador', name='rol',
            field=models.CharField(choices=[('admin', 'Administración'), ('caja', 'Caja')], default='caja', max_length=10),
        ),
        migrations.AddConstraint(
            model_name='operador',
            constraint=models.CheckConstraint(condition=models.Q(rol__in=['admin', 'caja']), name='operador_rol_admin_o_caja'),
        ),
        migrations.AlterField(
            model_name='configuracion', name='descuento_maximo',
            field=models.PositiveSmallIntegerField(
                default=10, verbose_name='descuento sin autorización (%)',
                help_text='Un descuento mayor a este porcentaje requiere la autorización de Administración.',
            ),
        ),
    ]
