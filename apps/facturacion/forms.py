import re
from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.forms import inlineformset_factory

from apps.recibos.models import Recibo

from .models import (
    MAX_DESCRIPTION_LENGTH,
    DetalleFactura,
    Factura,
    redondear_monto,
)


INPUT_CLASS = (
    'block w-full rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3 '
    'text-sm font-semibold text-slate-700 outline-none transition '
    'focus:border-intu-blue focus:bg-white focus:ring-4 focus:ring-intu-blue/5'
)


class FacturaForm(forms.ModelForm):
    tiene_recibo = forms.ChoiceField(
        choices=[
            ('no', 'No'),
            ('si', 'Sí'),
        ],
        initial='no',
        label='¿Tiene recibo asociado?',
        widget=forms.HiddenInput(),
    )
    tipo_identificacion = forms.ChoiceField(
        choices=[
            ('J', 'RIF (J)'),
            ('V', 'Cédula (V)'),
        ],
        initial='J',
        label='Tipo de identificación',
        widget=forms.Select(attrs={'class': INPUT_CLASS}),
    )

    class Meta:
        model = Factura
        fields = [
            'recibo_pago',
            'tiene_recibo',
            'fecha_emision',
            'razon_social',
            'tipo_identificacion',
            'rif',
            'domicilio_fiscal',
            'telefono',
            'condiciones_pago',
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
                    'placeholder': 'RIF: 12345678-9 · Cédula: 12345678',
                    'inputmode': 'text',
                    'maxlength': 20,
                },
            ),
            'domicilio_fiscal': forms.Textarea(
                attrs={'class': INPUT_CLASS, 'rows': 3},
            ),
            'telefono': forms.TextInput(attrs={'class': INPUT_CLASS}),
            'condiciones_pago': forms.TextInput(attrs={'class': INPUT_CLASS}),
        }
        labels = {
            'rif': 'Número de identificación',
        }

    def __init__(self, *args, receipt_prefill=None, **kwargs):
        super().__init__(*args, **kwargs)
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
        if self.instance.pk:
            self.fields.pop('fecha_emision')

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
        elif value.startswith('V'):
            tipo = 'V'
            numero = re.sub(r'[^0-9]', '', value[1:])
        elif re.fullmatch(r'[\d.\-\s]+', value):
            tipo = 'V'
            numero = re.sub(r'[^0-9]', '', value)
        else:
            tipo, numero = 'J', value
        self.initial['tipo_identificacion'] = tipo
        self.initial['rif'] = numero[:20]

    def clean_razon_social(self):
        return self.cleaned_data['razon_social'].strip()

    def clean_rif(self):
        return self.cleaned_data['rif'].strip()

    def clean(self):
        cleaned_data = super().clean()
        if (
            not self.instance.pk
            and cleaned_data.get('tiene_recibo') == 'no'
        ):
            cleaned_data['recibo_pago'] = None

        tipo = cleaned_data.get('tipo_identificacion')
        numero = cleaned_data.get('rif')
        if not tipo or not numero:
            return cleaned_data

        if tipo == 'J':
            formato = r'\d{8}-\d'
            mensaje = 'Para un RIF J, introduce 8 dígitos y el dígito verificador.'
        else:
            formato = r'\d{6,9}'
            mensaje = 'Para una cédula V, introduce entre 6 y 9 dígitos.'

        if not re.fullmatch(formato, numero):
            self.add_error('rif', ValidationError(mensaje))
            return cleaned_data

        cleaned_data['rif'] = f'{tipo}-{numero}'
        return cleaned_data

    def clean_domicilio_fiscal(self):
        return self.cleaned_data['domicilio_fiscal'].strip()

    def clean_telefono(self):
        value = self.cleaned_data.get('telefono')
        return value.strip() if value else None

    def clean_condiciones_pago(self):
        value = self.cleaned_data.get('condiciones_pago')
        return value.strip() if value else None


class DetalleFacturaForm(forms.ModelForm):
    class Meta:
        model = DetalleFactura
        fields = ['cantidad', 'descripcion', 'precio_unitario']
        widgets = {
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


DetalleFacturaFormSet = inlineformset_factory(
    Factura,
    DetalleFactura,
    form=DetalleFacturaForm,
    extra=1,
    can_delete=True,
    min_num=1,
    validate_min=True,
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


PAGE_SIZE_OPTIONS = (10, 25, 50, 100)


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
