import re
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import (
    MaxLengthValidator,
    MinValueValidator,
    RegexValidator,
)
from django.db import models
from django.utils import timezone


RIF_VALIDATOR = RegexValidator(
    regex=r'^(?:J-\d{8}-\d|V-\d{6,9}|E-[A-Z0-9]{6,18})$',
    message=(
        'Introduce un RIF J-12345678-9, una cédula V-12345678 '
        'o una identificación extranjera E-ABC12345.'
    ),
)
MAX_DESCRIPTION_LENGTH = 120
CENT = Decimal('0.01')
IVA_TASA_CHOICES = [
    (Decimal('16.00'), '16%'),
    (Decimal('8.00'), '8%'),
    (Decimal('0.00'), 'Exento'),
]
TIPO_ITEM_CATEGORIA_CHOICES = [
    ('servicios', 'Servicios'),
    ('venta', 'Venta'),
    ('arrendamiento', 'Arrendamiento'),
]


def redondear_monto(valor):
    return Decimal(valor).quantize(CENT, rounding=ROUND_HALF_UP)


def calcular_iva_linea(monto, tasa_iva):
    return redondear_monto(
        Decimal(monto) * Decimal(tasa_iva) / Decimal('100'),
    )


class ClienteFactura(models.Model):
    razon_social = models.CharField(
        max_length=255,
        verbose_name='Nombre o razón social',
    )
    rif = models.CharField(
        max_length=20,
        unique=True,
        validators=[RIF_VALIDATOR],
        verbose_name='RIF o identificación',
    )
    domicilio_fiscal = models.TextField(verbose_name='Domicilio fiscal')
    telefono = models.CharField(max_length=50, blank=True, null=True)
    fecha_creacion = models.DateTimeField(auto_now_add=True)
    fecha_actualizacion = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['razon_social', 'id']
        verbose_name = 'Cliente de facturación'
        verbose_name_plural = 'Clientes de facturación'

    def clean(self):
        super().clean()
        self.razon_social = self.razon_social.strip()
        self.rif = self.rif.strip().upper() if self.rif else self.rif
        if self.rif and not re.fullmatch(
            r'(?:J-\d{8}-\d|V-\d{6,9}|E-[A-Z0-9]{6,18})',
            self.rif,
        ):
            raise ValidationError({'rif': RIF_VALIDATOR.message})

    def __str__(self):
        return f'{self.razon_social} ({self.rif})'


class TipoItemFactura(models.Model):
    categoria = models.CharField(
        max_length=20,
        choices=TIPO_ITEM_CATEGORIA_CHOICES,
        verbose_name='Categoría',
    )
    nombre_servicio = models.CharField(
        max_length=255,
        verbose_name='Nombre del servicio o ítem',
    )
    tasa_iva = models.DecimalField(
        max_digits=4,
        decimal_places=2,
        choices=IVA_TASA_CHOICES,
        verbose_name='IVA',
    )

    class Meta:
        ordering = ['categoria', 'nombre_servicio', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['categoria', 'nombre_servicio'],
                name='facturacion_tipo_item_categoria_nombre_unicos',
            ),
        ]
        verbose_name = 'Tipo de ítem'
        verbose_name_plural = 'Tipos de ítems'

    def __str__(self):
        tasa = 'Exento' if self.tasa_iva == 0 else f'{self.tasa_iva}%'
        return (
            f'{self.get_categoria_display()} · '
            f'{self.nombre_servicio} · {tasa}'
        )


class SecuenciaFactura(models.Model):
    serie = models.CharField(max_length=10, unique=True)
    ultimo_numero = models.PositiveBigIntegerField(default=0)

    class Meta:
        ordering = ['serie']
        verbose_name = 'Secuencia de factura'
        verbose_name_plural = 'Secuencias de factura'

    def __str__(self):
        return self.serie


class Factura(models.Model):
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='facturas_creadas',
        verbose_name='Creada por',
    )
    recibo_pago = models.ForeignKey(
        'recibos.Recibo',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='facturas',
        verbose_name='Recibo de pago de origen',
    )
    numero_factura = models.CharField(
        max_length=50,
        unique=True,
        verbose_name='Número de factura',
    )
    fecha_emision = models.DateField(
        default=timezone.localdate,
        verbose_name='Fecha de emisión',
    )
    razon_social = models.CharField(
        max_length=255,
        verbose_name='Nombre o razón social',
    )
    rif = models.CharField(
        max_length=20,
        validators=[RIF_VALIDATOR],
        verbose_name='RIF o cédula',
    )
    domicilio_fiscal = models.TextField(verbose_name='Domicilio fiscal')
    telefono = models.CharField(max_length=50)
    condiciones_pago = models.CharField(max_length=150)
    subtotal = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal('0.00'),
        editable=False,
    )
    iva = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal('0.00'),
        editable=False,
        verbose_name='IVA total',
    )
    total = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal('0.00'),
        editable=False,
    )
    fecha_creacion = models.DateTimeField(auto_now_add=True)
    fecha_actualizacion = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-fecha_emision', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['recibo_pago'],
                name='facturacion_un_recibo_por_factura',
            ),
        ]
        verbose_name = 'Factura'
        verbose_name_plural = 'Facturas'

    def clean(self):
        super().clean()
        self.rif = self.rif.strip().upper() if self.rif else self.rif
        if self.rif and not re.fullmatch(
            r'(?:J-\d{8}-\d|V-\d{6,9}|E-[A-Z0-9]{6,18})',
            self.rif,
        ):
            raise ValidationError({'rif': RIF_VALIDATOR.message})

    def __str__(self):
        return self.numero_factura


class DetalleFactura(models.Model):
    factura = models.ForeignKey(
        Factura,
        on_delete=models.CASCADE,
        related_name='items',
    )
    tipo_item = models.ForeignKey(
        TipoItemFactura,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='detalles_factura',
        verbose_name='Tipo de ítem',
    )
    cantidad = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))],
    )
    descripcion = models.TextField(
        validators=[MaxLengthValidator(MAX_DESCRIPTION_LENGTH)],
    )
    precio_unitario = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.00'))],
        verbose_name='Precio unitario',
    )
    tasa_iva = models.DecimalField(
        max_digits=4,
        decimal_places=2,
        choices=IVA_TASA_CHOICES,
        default=Decimal('16.00'),
        verbose_name='Tasa de IVA aplicada',
    )
    monto_total = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal('0.00'),
        editable=False,
        verbose_name='Monto total',
    )
    monto_iva = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal('0.00'),
        editable=False,
        verbose_name='IVA del ítem',
    )

    class Meta:
        ordering = ['id']
        verbose_name = 'Ítem de factura'
        verbose_name_plural = 'Ítems de factura'

    def clean(self):
        super().clean()
        if self.cantidad is not None and self.precio_unitario is not None:
            self.monto_total = redondear_monto(self.cantidad * self.precio_unitario)
            self.monto_iva = calcular_iva_linea(
                self.monto_total,
                self.tasa_iva,
            )

    def __str__(self):
        return self.descripcion
