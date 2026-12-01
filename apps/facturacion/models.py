import re
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.core.validators import (
    MaxLengthValidator,
    MinValueValidator,
    RegexValidator,
)
from django.db import models
from django.utils import timezone


RIF_VALIDATOR = RegexValidator(
    regex=r'^(?:J-\d{8}-\d|V-\d{6,9})$',
    message='Introduce un RIF J-12345678-9 o una cédula V-12345678.',
)
MAX_DESCRIPTION_LENGTH = 120
CENT = Decimal('0.01')


def redondear_monto(valor):
    return Decimal(valor).quantize(CENT, rounding=ROUND_HALF_UP)


class SecuenciaFactura(models.Model):
    anio = models.PositiveSmallIntegerField(unique=True)
    ultimo_numero = models.PositiveBigIntegerField(default=0)

    class Meta:
        ordering = ['anio']
        verbose_name = 'Secuencia anual de factura'
        verbose_name_plural = 'Secuencias anuales de facturas'

    def __str__(self):
        return str(self.anio)


class Factura(models.Model):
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
    telefono = models.CharField(max_length=50, blank=True, null=True)
    condiciones_pago = models.CharField(max_length=150, blank=True, null=True)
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
        verbose_name='IVA (16%)',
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
            r'(?:J-\d{8}-\d|V-\d{6,9})',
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
    monto_total = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal('0.00'),
        editable=False,
        verbose_name='Monto total',
    )

    class Meta:
        ordering = ['id']
        verbose_name = 'Ítem de factura'
        verbose_name_plural = 'Ítems de factura'

    def clean(self):
        super().clean()
        if self.cantidad is not None and self.precio_unitario is not None:
            self.monto_total = redondear_monto(self.cantidad * self.precio_unitario)

    def __str__(self):
        return self.descripcion
