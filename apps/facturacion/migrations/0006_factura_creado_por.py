import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('facturacion', '0005_require_invoice_fields'),
    ]

    operations = [
        migrations.AddField(
            model_name='factura',
            name='creado_por',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='facturas_creadas',
                to=settings.AUTH_USER_MODEL,
                verbose_name='Creada por',
            ),
        ),
    ]
