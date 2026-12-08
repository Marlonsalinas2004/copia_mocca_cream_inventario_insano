import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('caja', '0016_recetas_estimadas')]
    operations = [
        migrations.CreateModel(
            name='FotoProducto',
            fields=[
                ('producto', models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE, primary_key=True,
                    related_name='foto', serialize=False, to='caja.producto',
                )),
                ('contenido', models.BinaryField()),
            ],
        ),
    ]
