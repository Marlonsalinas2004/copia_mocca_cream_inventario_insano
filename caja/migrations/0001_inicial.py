import django.db.models.deletion as deletion
from django.db import migrations, models


def cargar_catalogo(apps, schema_editor):
    Producto = apps.get_model('caja', 'Producto')
    Producto.objects.bulk_create([
        Producto(nombre='Vainilla', categoria='Clásicos', precio_centavos=150),
        Producto(nombre='Chocolate', categoria='Clásicos', precio_centavos=175),
        Producto(nombre='Fresa', categoria='Frutales', precio_centavos=150),
        Producto(nombre='Copa mixta', categoria='Copas', precio_centavos=325),
        Producto(nombre='Maracuyá', categoria='Frutales', precio_centavos=175),
        Producto(nombre='Copa de chocolate', categoria='Copas', precio_centavos=375),
    ])


class Migration(migrations.Migration):
    initial = True
    dependencies = []
    operations = [
        migrations.CreateModel(name='Producto', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('nombre', models.CharField(max_length=80)),
            ('categoria', models.CharField(max_length=40)),
            ('precio_centavos', models.PositiveIntegerField()),
            ('activo', models.BooleanField(default=True)),
        ]),
        migrations.CreateModel(name='Venta', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('token', models.UUIDField(unique=True)),
            ('fecha', models.DateTimeField(auto_now_add=True)),
            ('metodo_pago', models.CharField(max_length=16, choices=[('efectivo', 'Efectivo'), ('tarjeta', 'Tarjeta'), ('transferencia', 'Transferencia')])),
            ('total_centavos', models.PositiveIntegerField()),
        ]),
        migrations.CreateModel(name='Detalle', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('nombre', models.CharField(max_length=80)),
            ('cantidad', models.PositiveSmallIntegerField()),
            ('precio_centavos', models.PositiveIntegerField()),
            ('producto', models.ForeignKey(on_delete=deletion.PROTECT, to='caja.producto')),
            ('venta', models.ForeignKey(on_delete=deletion.CASCADE, related_name='detalles', to='caja.venta')),
        ]),
        migrations.CreateModel(name='Factura', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('estado_sri', models.CharField(default='simulado', max_length=20)),
            ('venta', models.OneToOneField(on_delete=deletion.PROTECT, related_name='factura', to='caja.venta')),
        ]),
        migrations.CreateModel(name='Impresion', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('fecha', models.DateTimeField(auto_now_add=True)),
            ('estado', models.CharField(default='simulada', max_length=20)),
            ('factura', models.ForeignKey(on_delete=deletion.CASCADE, related_name='impresiones', to='caja.factura')),
        ]),
        migrations.RunPython(cargar_catalogo, migrations.RunPython.noop),
    ]
