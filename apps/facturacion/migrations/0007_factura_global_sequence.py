import re

from django.db import migrations, models
from django.db.models import Sum


def crear_secuencia_global(apps, schema_editor):
    alias = schema_editor.connection.alias
    SecuenciaFactura = apps.get_model('facturacion', 'SecuenciaFactura')
    Factura = apps.get_model('facturacion', 'Factura')

    total_asignado = (
        SecuenciaFactura.objects.using(alias)
        .exclude(serie='global')
        .aggregate(total=Sum('ultimo_numero'))['total']
        or 0
    )
    mayor_correlativo = 0
    for numero in Factura.objects.using(alias).values_list(
        'numero_factura',
        flat=True,
    ).iterator():
        coincidencia = re.fullmatch(r'FAC-(\d{6})', numero)
        if coincidencia:
            mayor_correlativo = max(
                mayor_correlativo,
                int(coincidencia.group(1)),
            )

    SecuenciaFactura.objects.using(alias).get_or_create(
        serie='global',
        defaults={
            'ultimo_numero': max(total_asignado, mayor_correlativo),
        },
    )


def eliminar_secuencia_global(apps, schema_editor):
    alias = schema_editor.connection.alias
    SecuenciaFactura = apps.get_model('facturacion', 'SecuenciaFactura')
    SecuenciaFactura.objects.using(alias).filter(serie='global').delete()


class Migration(migrations.Migration):

    dependencies = [
        ('facturacion', '0006_factura_creado_por'),
    ]

    operations = [
        migrations.RenameField(
            model_name='secuenciafactura',
            old_name='anio',
            new_name='serie',
        ),
        migrations.AlterField(
            model_name='secuenciafactura',
            name='serie',
            field=models.CharField(max_length=10, unique=True),
        ),
        migrations.RunPython(
            crear_secuencia_global,
            eliminar_secuencia_global,
        ),
        migrations.AlterModelOptions(
            name='secuenciafactura',
            options={
                'ordering': ['serie'],
                'verbose_name': 'Secuencia de factura',
                'verbose_name_plural': 'Secuencias de factura',
            },
        ),
    ]
