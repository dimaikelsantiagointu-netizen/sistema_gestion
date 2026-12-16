import re
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Iterable
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.core.validators import (
    MaxLengthValidator,
    MinValueValidator,
    RegexValidator,
)
from django.db import models
from django.utils import timezone
from PIL import Image, UnidentifiedImageError


RIF_VALIDATOR = RegexValidator(
    regex=r'^(?:J-\d{8}-\d|V-\d{6,9}|E-[A-Z0-9]{6,18})$',
    message=(
        'Introduce un RIF J-12345678-9, una cédula V-12345678 '
        'o una identificación extranjera E-ABC12345.'
    ),
)
MAX_DESCRIPTION_LENGTH = 120
CENT = Decimal('0.01')
METODO_IVA_POR_RENGLON = 'por_renglon'
METODO_IVA_POR_ALICUOTA = 'por_alicuota'
METODOS_CALCULO_IVA = [
    (METODO_IVA_POR_RENGLON, 'Redondeo por renglón (histórico)'),
    (METODO_IVA_POR_ALICUOTA, 'Agrupado por alícuota'),
]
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
CONDICIONES_PAGO_CHOICES = [
    ('credito', 'Crédito'),
    ('anticipo', 'Pago Anticipado'),
    ('de_contado', 'De contado'),
]
MAX_RIF_DOCUMENT_SIZE = 5 * 1024 * 1024
RIF_IMAGE_FORMATS = {
    '.jpg': 'JPEG',
    '.jpeg': 'JPEG',
    '.png': 'PNG',
    '.webp': 'WEBP',
}


def redondear_monto(valor):
    return Decimal(valor).quantize(CENT, rounding=ROUND_HALF_UP)


def calcular_iva_linea(monto, tasa_iva):
    return redondear_monto(
        Decimal(monto) * Decimal(tasa_iva) / Decimal('100'),
    )


def calcular_desglose_iva(
    detalles: Iterable['DetalleFactura'],
    agrupar_por_alicuota: bool = True,
) -> dict[str, dict[str, Decimal]]:
    grupos = {}
    for detalle in detalles:
        tasa = Decimal(detalle.tasa_iva)
        grupo = grupos.setdefault(tasa, {
            'base': Decimal('0.00'),
            'iva': Decimal('0.00'),
        })
        grupo['base'] += Decimal(detalle.monto_total)
        if not agrupar_por_alicuota:
            grupo['iva'] += Decimal(detalle.monto_iva)

    desglose = {}
    for tasa, grupo in sorted(grupos.items()):
        base = redondear_monto(grupo['base'])
        iva = (
            calcular_iva_linea(base, tasa)
            if agrupar_por_alicuota
            else redondear_monto(grupo['iva'])
        )
        desglose[f'{tasa:.2f}'] = {'base': base, 'iva': iva}
    return desglose


def etiqueta_alicuota_iva(tasa_iva: Decimal) -> str:
    tasa = Decimal(tasa_iva)
    if tasa == 0:
        return 'Exento (0%)'
    if tasa == 8:
        return 'Reducida (8%)'
    if tasa == 16:
        return 'General (16%)'
    return f'Adicional ({tasa.normalize():f}%)'


def private_rif_storage():
    return FileSystemStorage(
        location=Path(settings.PRIVATE_MEDIA_ROOT) / 'facturacion',
    )


def rif_document_upload_path(instance, filename):
    extension = Path(filename).suffix.lower()
    return f'rif/{uuid.uuid4().hex}{extension}'


def validate_rif_document(uploaded_file):
    extension = Path(uploaded_file.name).suffix.lower()
    if uploaded_file.size > MAX_RIF_DOCUMENT_SIZE:
        raise ValidationError('El documento del RIF no puede superar 5 MB.')

    original_position = uploaded_file.tell()
    try:
        uploaded_file.seek(0)
        if extension == '.pdf':
            if uploaded_file.read(5) != b'%PDF-':
                raise ValidationError('El archivo no contiene un PDF válido.')
            return

        expected_format = RIF_IMAGE_FORMATS.get(extension)
        if not expected_format:
            raise ValidationError(
                'El documento del RIF debe ser JPG, PNG, WebP o PDF.',
            )
        try:
            with Image.open(uploaded_file) as image:
                if image.format != expected_format:
                    raise ValidationError(
                        'La extensión del archivo no coincide con su formato.',
                    )
                image.verify()
        except (Image.DecompressionBombError, OSError, UnidentifiedImageError) as exc:
            raise ValidationError('La imagen del RIF no es válida.') from exc
    finally:
        uploaded_file.seek(original_position)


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
    documento_rif = models.FileField(
        upload_to=rif_document_upload_path,
        storage=private_rif_storage,
        validators=[validate_rif_document],
        blank=True,
        verbose_name='Documento del RIF',
    )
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
    condiciones_pago = models.CharField(
        max_length=150,
        choices=CONDICIONES_PAGO_CHOICES,
    )
    subtotal = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal('0.00'),
        editable=False,
    )
    base_exenta = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal('0.00'),
        editable=False,
        verbose_name='Base exenta',
    )
    base_iva_8 = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal('0.00'),
        editable=False,
        verbose_name='Base imponible de IVA reducido (8%)',
    )
    monto_iva_8 = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal('0.00'),
        editable=False,
        verbose_name='IVA reducido (8%)',
    )
    base_iva_16 = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal('0.00'),
        editable=False,
        verbose_name='Base imponible de IVA general (16%)',
    )
    monto_iva_16 = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal('0.00'),
        editable=False,
        verbose_name='IVA general (16%)',
    )
    desglose_iva = models.JSONField(default=dict, editable=False)
    metodo_calculo_iva = models.CharField(
        max_length=20,
        choices=METODOS_CALCULO_IVA,
        default=METODO_IVA_POR_ALICUOTA,
        editable=False,
        verbose_name='Método de cálculo del IVA',
    )
    total_iva = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal('0.00'),
        editable=False,
        verbose_name='IVA total',
    )
    total_general = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=Decimal('0.00'),
        editable=False,
    )
    fecha_creacion = models.DateTimeField(auto_now_add=True)
    fecha_actualizacion = models.DateTimeField(auto_now=True)
    actualizado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='facturas_actualizadas',
        verbose_name='Última modificación por',
    )
    anulada = models.BooleanField(default=False, verbose_name='Anulada')
    fecha_anulacion = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Fecha de anulación',
    )
    anulada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='facturas_anuladas',
        verbose_name='Anulada por',
    )
    motivo_anulacion = models.TextField(
        blank=True,
        verbose_name='Motivo de anulación',
    )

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


class HistorialFactura(models.Model):
    ACCION_CHOICES = [
        ('creada', 'Creada'),
        ('modificada', 'Modificada'),
        ('anulada', 'Anulada'),
        ('anticipo_reversado', 'Anticipo reversado'),
    ]
    factura = models.ForeignKey(
        Factura,
        on_delete=models.PROTECT,
        related_name='historial',
    )
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='historial_facturas',
    )
    accion = models.CharField(max_length=30, choices=ACCION_CHOICES)
    motivo = models.TextField(blank=True)
    cambios = models.JSONField(default=dict)
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-fecha', '-pk']
        verbose_name = 'Historial de factura'
        verbose_name_plural = 'Historial de facturas'

    def __str__(self):
        return f'{self.factura.numero_factura} · {self.accion}'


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

    def __str__(self):
        return self.descripcion
