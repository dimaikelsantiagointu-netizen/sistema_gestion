import re
from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.forms import inlineformset_factory

from apps.recibos.models import Recibo

from .models import (
    MAX_DESCRIPTION_LENGTH,
    ClienteFactura,
    DetalleFactura,
    Factura,
    TIPO_ITEM_CATEGORIA_CHOICES,
    TipoItemFactura,
    redondear_monto,
)


INPUT_CLASS = (
    'block w-full rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3 '
    'text-sm font-semibold text-slate-700 outline-none transition '
    'focus:border-intu-blue focus:bg-white focus:ring-4 focus:ring-intu-blue/5'
)
CONDICIONES_PAGO_CHOICES = [
    ('credito', 'Crédito'),
    ('de_contado', 'De contado'),
    ('anticipo', 'Anticipo'),
]
TIPO_IDENTIFICACION_CHOICES = [
    ('J', 'RIF (J)'),
    ('V', 'Cédula (V)'),
    ('E', 'Extranjero (E)'),
]


class IdentificacionFormMixin:
    def _set_identification_initial(self, value):
        value = (value or '').strip().upper()
        if value.startswith('J'):
            digits = re.sub(r'[^0-9]', '', value[1:])
            tipo = 'J'
            numero = (
                f'{digits[:8]}-{digits[8]}'
                if len(digits) == 9
                else digits
            )
        elif value.startswith(('V', 'E')):
            tipo = value[0]
            numero = re.sub(r'[^A-Z0-9]', '', value[1:])
        elif re.fullmatch(r'[\d.\-\s]+', value):
            tipo = 'V'
            numero = re.sub(r'[^0-9]', '', value)
        else:
            tipo, numero = 'J', value
        self.initial['tipo_identificacion'] = tipo
        self.initial['rif'] = numero[:20]

    def clean_rif(self):
        return self.cleaned_data['rif'].strip().upper()

    def _clean_identification(self, cleaned_data):
        tipo = cleaned_data.get('tipo_identificacion')
        numero = cleaned_data.get('rif')
        if not tipo or not numero:
            return cleaned_data

        if tipo == 'J':
            formato = r'\d{8}-\d'
            mensaje = 'Para un RIF J, introduce 8 dígitos y el dígito verificador.'
        elif tipo == 'V':
            formato = r'\d{6,9}'
            mensaje = 'Para una cédula V, introduce entre 6 y 9 dígitos.'
        else:
            formato = r'[A-Z0-9]{6,18}'
            mensaje = 'Para una identificación extranjera E, introduce de 6 a 18 letras o dígitos.'

        if not re.fullmatch(formato, numero):
            self.add_error('rif', ValidationError(mensaje))
            return cleaned_data

        cleaned_data['rif'] = f'{tipo}-{numero}'
        return cleaned_data


class FacturaForm(IdentificacionFormMixin, forms.ModelForm):
    usar_cliente = forms.ChoiceField(
        choices=[
            ('no', 'No'),
            ('si', 'Sí'),
        ],
        initial='no',
        label='¿Quieres usar los datos de un cliente existente?',
        widget=forms.HiddenInput(),
    )
    cliente_existente = forms.ModelChoiceField(
        queryset=ClienteFactura.objects.none(),
        required=False,
        label='Seleccionar cliente',
        empty_label='Selecciona un cliente',
        widget=forms.Select(attrs={'class': INPUT_CLASS}),
    )
    tipo_identificacion = forms.ChoiceField(
        choices=TIPO_IDENTIFICACION_CHOICES,
        initial='J',
        label='Tipo de identificación',
        widget=forms.Select(attrs={'class': INPUT_CLASS}),
    )
    condiciones_pago = forms.ChoiceField(
        required=True,
        choices=[('', 'Seleccione una condición')] + CONDICIONES_PAGO_CHOICES,
        label='Condiciones de pago',
        widget=forms.Select(attrs={'class': INPUT_CLASS}),
    )
    monto_anticipo = forms.DecimalField(
        required=False,
        min_value=Decimal('0.00'),
        max_digits=15,
        decimal_places=2,
        initial=Decimal('0.00'),
        label='Anticipo abonado (Bs.)',
        widget=forms.NumberInput(attrs={
            'class': INPUT_CLASS,
            'min': '0',
            'step': '0.01',
        }),
    )
    tiene_recibo = forms.ChoiceField(
        choices=[
            ('no', 'No'),
            ('si', 'Sí'),
        ],
        initial='no',
        label='¿Tiene recibo asociado?',
        widget=forms.HiddenInput(),
    )
    class Meta:
        model = Factura
        fields = [
            'recibo_pago',
            'tiene_recibo',
            'usar_cliente',
            'cliente_existente',
            'fecha_emision',
            'razon_social',
            'tipo_identificacion',
            'rif',
            'domicilio_fiscal',
            'telefono',
            'condiciones_pago',
            'monto_anticipo',
        ]
        widgets = {
            'recibo_pago': forms.HiddenInput(),
            'fecha_emision': forms.DateInput(
                attrs={'class': INPUT_CLASS, 'type': 'date'},
                format='%Y-%m-%d',
            ),
            'razon_social': forms.TextInput(attrs={'class': INPUT_CLASS}),
            'rif': forms.TextInput(
                attrs={
                    'class': INPUT_CLASS,
                    'placeholder': 'RIF, cédula o identificación extranjera',
                    'inputmode': 'text',
                    'maxlength': 20,
                },
            ),
            'domicilio_fiscal': forms.Textarea(
                attrs={'class': INPUT_CLASS, 'rows': 3},
            ),
            'telefono': forms.TextInput(attrs={'class': INPUT_CLASS}),
        }
        labels = {
            'rif': 'Número de identificación',
        }

    def __init__(
        self,
        *args,
        receipt_prefill=None,
        client_prefill=None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields.pop('usar_cliente')
            self.fields.pop('cliente_existente')
        else:
            self.fields['cliente_existente'].queryset = (
                ClienteFactura.objects.all()
            )
        current_payment_condition = self.instance.condiciones_pago
        if (
            current_payment_condition
            and current_payment_condition not in dict(CONDICIONES_PAGO_CHOICES)
        ):
            self.fields['condiciones_pago'].choices += [
                (current_payment_condition, current_payment_condition),
            ]
        if self.instance.pk:
            self.fields.pop('recibo_pago')
            self.fields.pop('tiene_recibo')
            self._set_identification_initial(self.instance.rif)
        else:
            self.fields['recibo_pago'].queryset = Recibo.objects.none()
            receipt_id = self.data.get('recibo_pago') if self.is_bound else None
            if receipt_id and str(receipt_id).isdecimal():
                self.fields['recibo_pago'].queryset = Recibo.objects.filter(
                    pk=receipt_id,
                    anulado=False,
                    facturas__isnull=True,
                )
            if receipt_prefill is not None and not self.is_bound:
                self.initial['recibo_pago'] = receipt_prefill.pk
                self.initial['tiene_recibo'] = 'si'
                self.initial['razon_social'] = receipt_prefill.nombre.strip()[:255]
                self._set_identification_initial(
                    receipt_prefill.rif_cedula_identidad,
                )
                self.fields['recibo_pago'].queryset = Recibo.objects.filter(
                    pk=receipt_prefill.pk,
                    anulado=False,
                    facturas__isnull=True,
                )
            elif client_prefill is not None and not self.is_bound:
                self.initial['usar_cliente'] = 'si'
                self.initial['cliente_existente'] = client_prefill.pk
                self.initial['razon_social'] = client_prefill.razon_social
                self._set_identification_initial(client_prefill.rif)
                self.initial['domicilio_fiscal'] = (
                    client_prefill.domicilio_fiscal
                )
                self.initial['telefono'] = client_prefill.telefono
        if self.instance.pk:
            self.fields.pop('fecha_emision')
            self.fields.pop('monto_anticipo')

    def clean_razon_social(self):
        return self.cleaned_data['razon_social'].strip()

    def clean_monto_anticipo(self):
        return self.cleaned_data.get('monto_anticipo') or Decimal('0.00')

    def clean(self):
        cleaned_data = super().clean()
        if (
            not self.instance.pk
            and cleaned_data.get('tiene_recibo') == 'no'
        ):
            cleaned_data['recibo_pago'] = None
        if (
            not self.instance.pk
            and cleaned_data.get('usar_cliente') == 'si'
            and not cleaned_data.get('cliente_existente')
        ):
            self.add_error(
                'cliente_existente',
                ValidationError(
                    'Selecciona un cliente desde la sección de clientes.',
                ),
            )

        return self._clean_identification(cleaned_data)

    def clean_domicilio_fiscal(self):
        return self.cleaned_data['domicilio_fiscal'].strip()

    def clean_telefono(self):
        return self.cleaned_data['telefono'].strip()

    def clean_condiciones_pago(self):
        value = self.cleaned_data.get('condiciones_pago')
        return value.strip() if value else None


class ClienteFacturaForm(IdentificacionFormMixin, forms.ModelForm):
    tipo_identificacion = forms.ChoiceField(
        choices=TIPO_IDENTIFICACION_CHOICES,
        initial='J',
        label='Tipo de identificación',
        widget=forms.Select(attrs={'class': INPUT_CLASS}),
    )

    class Meta:
        model = ClienteFactura
        fields = [
            'razon_social',
            'tipo_identificacion',
            'rif',
            'domicilio_fiscal',
            'telefono',
            'documento_rif',
        ]
        widgets = {
            'razon_social': forms.TextInput(attrs={'class': INPUT_CLASS}),
            'rif': forms.TextInput(
                attrs={
                    'class': INPUT_CLASS,
                    'placeholder': 'RIF, cédula o identificación extranjera',
                    'inputmode': 'text',
                    'maxlength': 20,
                },
            ),
            'domicilio_fiscal': forms.Textarea(
                attrs={'class': INPUT_CLASS, 'rows': 3},
            ),
            'telefono': forms.TextInput(attrs={'class': INPUT_CLASS}),
            'documento_rif': forms.FileInput(
                attrs={
                    'class': INPUT_CLASS,
                    'accept': '.jpg,.jpeg,.png,.webp,.pdf',
                },
            ),
        }
        labels = {
            'rif': 'Número de identificación',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['documento_rif'].required = not bool(self.instance.pk)
        if self.instance.pk:
            self._set_identification_initial(self.instance.rif)

    def clean_razon_social(self):
        return self.cleaned_data['razon_social'].strip()

    def clean(self):
        return self._clean_identification(super().clean())

    def clean_telefono(self):
        value = self.cleaned_data.get('telefono')
        return value.strip() if value else None


class TipoItemFacturaForm(forms.ModelForm):
    class Meta:
        model = TipoItemFactura
        fields = ['categoria', 'nombre_servicio', 'tasa_iva']
        widgets = {
            'categoria': forms.Select(attrs={'class': INPUT_CLASS}),
            'nombre_servicio': forms.TextInput(
                attrs={'class': INPUT_CLASS, 'maxlength': 255},
            ),
            'tasa_iva': forms.Select(attrs={'class': INPUT_CLASS}),
        }
        labels = {
            'nombre_servicio': 'Nombre del servicio o ítem',
            'tasa_iva': 'IVA aplicable',
        }

    def clean_nombre_servicio(self):
        return self.cleaned_data['nombre_servicio'].strip()


class DetalleFacturaForm(forms.ModelForm):
    class Meta:
        model = DetalleFactura
        fields = [
            'tipo_item',
            'cantidad',
            'descripcion',
            'precio_unitario',
        ]
        widgets = {
            'tipo_item': forms.Select(attrs={'class': INPUT_CLASS}),
            'cantidad': forms.NumberInput(
                attrs={'class': INPUT_CLASS, 'min': '0.01', 'step': '0.01'},
            ),
            'descripcion': forms.TextInput(
                attrs={
                    'class': INPUT_CLASS,
                    'maxlength': MAX_DESCRIPTION_LENGTH,
                },
            ),
            'precio_unitario': forms.NumberInput(
                attrs={'class': INPUT_CLASS, 'min': '0', 'step': '0.01'},
            ),
        }
        labels = {
            'cantidad': 'Cantidad',
            'descripcion': 'Descripción',
            'precio_unitario': 'Precio unitario',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['tipo_item'].queryset = TipoItemFactura.objects.all()
        self.fields['tipo_item'].required = True

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get('DELETE'):
            return cleaned_data

        tipo_item = cleaned_data.get('tipo_item')
        descripcion = cleaned_data.get('descripcion', '').strip()
        if descripcion:
            cleaned_data['descripcion'] = descripcion

        if tipo_item:
            if (
                not self.instance.pk
                or tipo_item.pk != self.instance.tipo_item_id
            ):
                self.instance.tasa_iva = tipo_item.tasa_iva
        elif not self.instance.pk or 'tipo_item' in self.changed_data:
            self.instance.tasa_iva = Decimal('16.00')

        return cleaned_data

MAX_ITEMS_PER_FACTURA = 15


DetalleFacturaFormSet = inlineformset_factory(
    Factura,
    DetalleFactura,
    form=DetalleFacturaForm,
    extra=0,
    can_delete=True,
    min_num=1,
    validate_min=True,
    max_num=MAX_ITEMS_PER_FACTURA,
    validate_max=True,
)


class SeleccionarReciboForm(forms.Form):
    q = forms.CharField(
        required=False,
        label='Buscar recibo',
        widget=forms.TextInput(
            attrs={
                'class': INPUT_CLASS,
                'placeholder': 'Número, nombre o RIF',
            },
        ),
    )


class BuscarClientesForm(forms.Form):
    q = forms.CharField(
        required=False,
        label='Buscar cliente',
        widget=forms.TextInput(
            attrs={
                'class': INPUT_CLASS,
                'placeholder': 'Buscar en todos los datos del cliente',
            },
        ),
    )
    razon_social = forms.CharField(
        required=False,
        max_length=255,
        label='Nombre o razón social',
        widget=forms.TextInput(attrs={
            'class': INPUT_CLASS,
            'placeholder': 'Nombre del cliente',
        }),
    )
    rif = forms.CharField(
        required=False,
        max_length=20,
        label='Identificación',
        widget=forms.TextInput(attrs={
            'class': INPUT_CLASS,
            'placeholder': 'RIF, cédula o extranjero',
        }),
    )
    telefono = forms.CharField(
        required=False,
        max_length=50,
        label='Teléfono',
        widget=forms.TextInput(attrs={
            'class': INPUT_CLASS,
            'placeholder': 'Teléfono del cliente',
        }),
    )
    domicilio_fiscal = forms.CharField(
        required=False,
        max_length=100,
        label='Domicilio fiscal',
        widget=forms.TextInput(attrs={
            'class': INPUT_CLASS,
            'placeholder': 'Buscar por domicilio',
        }),
    )


PAGE_SIZE_OPTIONS = (10, 25, 50, 100)


class MotivoFacturaForm(forms.Form):
    motivo = forms.CharField(
        min_length=5,
        max_length=500,
        label='Motivo',
        widget=forms.Textarea(attrs={
            'class': INPUT_CLASS,
            'rows': 3,
            'maxlength': 500,
        }),
    )


class FiltroFacturasForm(forms.Form):
    q = forms.CharField(
        required=False,
        max_length=100,
        label='Buscar',
        widget=forms.TextInput(
            attrs={
                'class': INPUT_CLASS,
                'placeholder': 'Número, razón social, RIF o cédula',
            },
        ),
    )
    fecha_desde = forms.DateField(
        required=False,
        label='Desde',
        widget=forms.DateInput(
            attrs={'class': INPUT_CLASS, 'type': 'date'},
            format='%Y-%m-%d',
        ),
    )
    fecha_hasta = forms.DateField(
        required=False,
        label='Hasta',
        widget=forms.DateInput(
            attrs={'class': INPUT_CLASS, 'type': 'date'},
            format='%Y-%m-%d',
        ),
    )
    condicion_pago = forms.ChoiceField(
        required=False,
        label='Condición de pago',
        choices=[('', 'Todas')] + CONDICIONES_PAGO_CHOICES,
        widget=forms.Select(attrs={'class': INPUT_CLASS}),
    )
    tipo_servicio = forms.ChoiceField(
        required=False,
        label='Tipo de servicio',
        choices=[('', 'Todos')] + TIPO_ITEM_CATEGORIA_CHOICES,
        widget=forms.Select(attrs={'class': INPUT_CLASS}),
    )
    recibo = forms.ChoiceField(
        required=False,
        label='Recibo asociado',
        choices=[
            ('', 'Todos'),
            ('si', 'Con recibo'),
            ('no', 'Sin recibo'),
        ],
        widget=forms.Select(attrs={'class': INPUT_CLASS}),
    )
    estado_factura = forms.ChoiceField(
        required=False,
        label='Estado',
        choices=[
            ('vigentes', 'Vigentes'),
            ('anuladas', 'Anuladas'),
            ('todas', 'Todas'),
        ],
        initial='vigentes',
        widget=forms.Select(attrs={'class': INPUT_CLASS}),
    )
    page_size = forms.ChoiceField(
        required=False,
        label='Por página',
        choices=[
            (str(size), str(size))
            for size in PAGE_SIZE_OPTIONS
        ],
        initial='10',
        widget=forms.Select(attrs={'class': INPUT_CLASS}),
    )

    def clean(self):
        cleaned_data = super().clean()
        fecha_desde = cleaned_data.get('fecha_desde')
        fecha_hasta = cleaned_data.get('fecha_hasta')
        if fecha_desde and fecha_hasta and fecha_desde > fecha_hasta:
            raise forms.ValidationError(
                'La fecha inicial no puede ser posterior a la fecha final.',
            )
        return cleaned_data


def calcular_total_linea(cantidad, precio_unitario):
    return redondear_monto(Decimal(cantidad) * Decimal(precio_unitario))
