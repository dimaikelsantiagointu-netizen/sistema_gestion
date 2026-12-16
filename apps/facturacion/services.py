from decimal import Decimal
import re

from django.core.exceptions import ValidationError
from django.db import transaction

from .forms import calcular_total_linea
from .models import (
    DetalleFactura,
    Factura,
    HistorialFactura,
    METODO_IVA_POR_RENGLON,
    SecuenciaFactura,
    calcular_desglose_iva,
    calcular_iva_linea,
)


def _factura_con_mayor_numero():
    factura_mayor = None
    numero_mayor = -1
    for factura in Factura.objects.only(
        'pk',
        'numero_factura',
        'fecha_emision',
    ).iterator():
        match = re.search(r'(\d+)$', factura.numero_factura)
        numero = int(match.group(1)) if match else -1
        if (
            factura_mayor is None
            or numero > numero_mayor
            or (
                numero == numero_mayor
                and factura_mayor
                and factura.pk > factura_mayor.pk
            )
        ):
            factura_mayor = factura
            numero_mayor = numero
    return factura_mayor, numero_mayor


@transaction.atomic
def generar_numero_factura():
    secuencia, _ = SecuenciaFactura.objects.select_for_update().get_or_create(
        serie='global',
        defaults={'ultimo_numero': 0},
    )
    _, mayor_numero_existente = _factura_con_mayor_numero()
    secuencia.ultimo_numero = max(
        secuencia.ultimo_numero,
        mayor_numero_existente,
    ) + 1
    secuencia.save(update_fields=['ultimo_numero'])
    return f'FAC-{secuencia.ultimo_numero:06d}'


def _snapshot_factura(factura):
    snapshot = {
        'numero_factura': factura.numero_factura,
        'fecha_emision': factura.fecha_emision.isoformat(),
        'razon_social': factura.razon_social,
        'rif': factura.rif,
        'domicilio_fiscal': factura.domicilio_fiscal,
        'telefono': factura.telefono,
        'condiciones_pago': factura.condiciones_pago,
        'subtotal': str(factura.subtotal),
        'base_exenta': str(factura.base_exenta),
        'base_iva_8': str(factura.base_iva_8),
        'monto_iva_8': str(factura.monto_iva_8),
        'base_iva_16': str(factura.base_iva_16),
        'monto_iva_16': str(factura.monto_iva_16),
        'total_iva': str(factura.total_iva),
        'total_general': str(factura.total_general),
        'anulada': factura.anulada,
        'items': [
            {
                'tipo_item': detalle.tipo_item_id,
                'cantidad': str(detalle.cantidad),
                'descripcion': detalle.descripcion,
                'precio_unitario': str(detalle.precio_unitario),
                'tasa_iva': str(detalle.tasa_iva),
                'monto_total': str(detalle.monto_total),
                **(
                    {'monto_iva': str(detalle.monto_iva)}
                    if factura.metodo_calculo_iva == METODO_IVA_POR_RENGLON
                    else {}
                ),
            }
            for detalle in factura.items.order_by('pk')
        ],
    }
    desglose = factura.desglose_iva or {}
    for tasa, campos in (
        ('0.00', ('base_exenta',)),
        ('8.00', ('base_iva_8', 'monto_iva_8')),
        ('16.00', ('base_iva_16', 'monto_iva_16')),
    ):
        if tasa not in desglose:
            for campo in campos:
                snapshot.pop(campo, None)
    return snapshot


def _actualizar_totales_iva(factura, detalles):
    agrupado = factura.metodo_calculo_iva != METODO_IVA_POR_RENGLON
    desglose = calcular_desglose_iva(
        detalles,
        agrupar_por_alicuota=agrupado,
    )
    factura.desglose_iva = {
        tasa: {
            campo: str(valor)
            for campo, valor in importes.items()
        }
        for tasa, importes in desglose.items()
    }

    por_tasa = {
        Decimal(tasa): importes
        for tasa, importes in desglose.items()
    }
    factura.base_exenta = por_tasa.get(
        Decimal('0.00'),
        {'base': Decimal('0.00')},
    )['base']
    factura.base_iva_8 = por_tasa.get(
        Decimal('8.00'),
        {'base': Decimal('0.00')},
    )['base']
    factura.monto_iva_8 = por_tasa.get(
        Decimal('8.00'),
        {'iva': Decimal('0.00')},
    )['iva']
    factura.base_iva_16 = por_tasa.get(
        Decimal('16.00'),
        {'base': Decimal('0.00')},
    )['base']
    factura.monto_iva_16 = por_tasa.get(
        Decimal('16.00'),
        {'iva': Decimal('0.00')},
    )['iva']
    factura.subtotal = sum(
        (importes['base'] for importes in desglose.values()),
        Decimal('0.00'),
    )
    factura.total_iva = sum(
        (importes['iva'] for importes in desglose.values()),
        Decimal('0.00'),
    )
    factura.total_general = factura.subtotal + factura.total_iva


@transaction.atomic
def guardar_factura(form, formset, creador):
    factura = form.save(commit=False)
    es_nueva = factura.pk is None
    snapshot_anterior = None
    if es_nueva:
        SecuenciaFactura.objects.select_for_update().get_or_create(
            serie='global',
            defaults={'ultimo_numero': 0},
        )
        ultima_factura, _ = _factura_con_mayor_numero()
        if (
            ultima_factura
            and factura.fecha_emision < ultima_factura.fecha_emision
        ):
            raise ValidationError({
                'fecha_emision': (
                    'La fecha de emisión debe ser igual o posterior a la '
                    'última factura emitida '
                    f'({ultima_factura.fecha_emision:%d/%m/%Y}).'
                ),
            })
        factura.creado_por = creador
        factura.actualizado_por = creador
        factura.numero_factura = generar_numero_factura()
    else:
        factura_bloqueada = Factura.objects.select_for_update().get(
            pk=factura.pk,
        )
        if factura_bloqueada.anulada:
            raise ValidationError('No se puede editar una factura anulada.')
        snapshot_anterior = _snapshot_factura(factura_bloqueada)
        factura.actualizado_por = creador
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
        if factura.metodo_calculo_iva == METODO_IVA_POR_RENGLON:
            detalle.monto_iva = calcular_iva_linea(
                detalle.monto_total,
                detalle.tasa_iva,
            )
        else:
            detalle.monto_iva = Decimal('0.00')
        detalle.save()
    formset.save_m2m()

    detalles_factura = list(DetalleFactura.objects.filter(factura=factura))
    for detalle in detalles_factura:
        detalle.full_clean()
        if factura.metodo_calculo_iva == METODO_IVA_POR_RENGLON:
            detalle.monto_iva = calcular_iva_linea(
                detalle.monto_total,
                detalle.tasa_iva,
            )
        else:
            detalle.monto_iva = Decimal('0.00')
        detalle.save(update_fields=['monto_total', 'monto_iva'])

    _actualizar_totales_iva(factura, detalles_factura)
    factura.full_clean()
    factura.save(
        update_fields=[
            'subtotal',
            'base_exenta',
            'base_iva_8',
            'monto_iva_8',
            'base_iva_16',
            'monto_iva_16',
            'desglose_iva',
            'total_iva',
            'total_general',
            'fecha_actualizacion',
            'actualizado_por',
        ],
    )
    snapshot_nuevo = _snapshot_factura(factura)
    if es_nueva:
        HistorialFactura.objects.create(
            factura=factura,
            usuario=creador,
            accion='creada',
            cambios={'despues': snapshot_nuevo},
        )
    elif snapshot_anterior != snapshot_nuevo:
        HistorialFactura.objects.create(
            factura=factura,
            usuario=creador,
            accion='modificada',
            cambios={
                'antes': snapshot_anterior,
                'despues': snapshot_nuevo,
            },
        )
    return factura
