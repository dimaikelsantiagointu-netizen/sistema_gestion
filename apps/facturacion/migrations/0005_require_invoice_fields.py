from django.db import migrations, models


def normalize_nullable_invoice_fields(apps, schema_editor):
    Factura = apps.get_model('facturacion', 'Factura')
    database = schema_editor.connection.alias
    Factura.objects.using(database).filter(telefono__isnull=True).update(
        telefono='',
    )
    Factura.objects.using(database).filter(
        condiciones_pago__isnull=True,
    ).update(condiciones_pago='')


class Migration(migrations.Migration):

    dependencies = [
        ('facturacion', '0004_detallefactura_monto_iva_detallefactura_tasa_iva_and_more'),
    ]

    operations = [
        migrations.RunPython(
            normalize_nullable_invoice_fields,
            migrations.RunPython.noop,
        ),
        migrations.AlterField(
            model_name='factura',
            name='telefono',
            field=models.CharField(max_length=50),
        ),
        migrations.AlterField(
            model_name='factura',
            name='condiciones_pago',
            field=models.CharField(max_length=150),
        ),
    ]
