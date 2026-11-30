from decimal import Decimal

from django.db import transaction

from .forms import calcular_total_linea
from .models import DetalleFactura, Factura, SecuenciaFactura, redondear_monto


IVA_TASA = Decimal('0.16')


@transaction.atomic
def generar_numero_factura(anio):
    secuencia, _ = SecuenciaFactura.objects.select_for_update().get_or_create(
        anio=anio,
        defaults={'ultimo_numero': 0},
    )
    secuencia.ultimo_numero += 1
    secuencia.save(update_fields=['ultimo_numero'])
    return f'FAC-{anio}-{secuencia.ultimo_numero:06d}'


@transaction.atomic
def guardar_factura(form, formset):
    factura = form.save(commit=False)
    if factura.pk is None:
        factura.numero_factura = generar_numero_factura(
            factura.fecha_emision.year,
        )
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

    factura.subtotal = sum(
        DetalleFactura.objects.filter(factura=factura).values_list(
            'monto_total',
            flat=True,
        ),
        Decimal('0.00'),
    )
    factura.iva = redondear_monto(factura.subtotal * IVA_TASA)
    factura.total = factura.subtotal + factura.iva
    factura.full_clean()
    factura.save(
        update_fields=['subtotal', 'iva', 'total', 'fecha_actualizacion'],
    )
    return factura
