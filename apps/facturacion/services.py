from decimal import Decimal

from django.db import transaction

from .forms import calcular_total_linea
from .models import (
    DetalleFactura,
    Factura,
    SecuenciaFactura,
)


@transaction.atomic
def generar_numero_factura():
    secuencia, _ = SecuenciaFactura.objects.select_for_update().get_or_create(
        serie='global',
        defaults={'ultimo_numero': 0},
    )
    secuencia.ultimo_numero += 1
    secuencia.save(update_fields=['ultimo_numero'])
    return f'FAC-{secuencia.ultimo_numero:06d}'


@transaction.atomic
def guardar_factura(form, formset, creador):
    factura = form.save(commit=False)
    if factura.pk is None:
        factura.creado_por = creador
        factura.numero_factura = generar_numero_factura()
    factura.save()
    formset.instance = factura

    detalles = formset.save(commit=False)
    for detalle in formset.deleted_objects:
        detalle.delete()

    for detalle in detalles:
        detalle.monto_total = calcular_total_linea(
            detalle.cantidad,
            detalle.precio_unitario,
        )
        detalle.full_clean()
        detalle.save()
    formset.save_m2m()

    detalles_factura = DetalleFactura.objects.filter(factura=factura)
    for detalle in detalles_factura:
        detalle.full_clean()
        detalle.save(update_fields=['monto_total', 'monto_iva'])

    factura.subtotal = sum(
        DetalleFactura.objects.filter(factura=factura).values_list(
            'monto_total',
            flat=True,
        ),
        Decimal('0.00'),
    )
    factura.iva = sum(
        DetalleFactura.objects.filter(factura=factura).values_list(
            'monto_iva',
            flat=True,
        ),
        Decimal('0.00'),
    )
    factura.total = factura.subtotal + factura.iva
    factura.full_clean()
    factura.save(
        update_fields=['subtotal', 'iva', 'total', 'fecha_actualizacion'],
    )
    return factura
