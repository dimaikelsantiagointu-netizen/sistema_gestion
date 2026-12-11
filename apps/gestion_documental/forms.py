from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q

from apps.territorio.models import Comuna, Estado, Municipio, Parroquia

from .models import (
    Expediente,
    OficinaRegistroPublico,
    TipoDocumento,
    Titular,
    validate_pdf_file,
)


INPUT_CLASS = (
    'block w-full rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3 '
    'text-sm font-semibold text-slate-700 outline-none transition '
    'focus:border-intu-blue focus:bg-white focus:ring-4 focus:ring-intu-blue/5'
)


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultiplePDFField(forms.FileField):
    widget = MultipleFileInput

    def clean(self, data, initial=None):
        if not data:
            if self.required:
                raise ValidationError(self.error_messages['required'], code='required')
            return []

        uploads = data if isinstance(data, (list, tuple)) else [data]
        archivos_limpios = []
        for upload in uploads:
            archivo = super().clean(upload, initial)
            validate_pdf_file(archivo)
            archivos_limpios.append(archivo)
        return archivos_limpios


class ExpedienteForm(forms.ModelForm):
    archivos = MultiplePDFField(
        required=False,
        label='Archivos PDF (máximo 5 MB cada uno)',
        help_text='Puedes seleccionar varios PDF. Cada archivo puede pesar hasta 5 MB.',
    )

    class Meta:
        model = Expediente
        fields = [
            'estado',
            'municipio',
            'parroquia',
            'comuna',
            'tipo_documento',
            'titular',
            'oficina_registro_publico',
            'nombre_libro',
            'numero_tomo',
            'numero_folio',
            'numero_protocolo',
            'fecha_registro',
            'superficie_m2',
            'utm_zona',
            'utm_este',
            'utm_norte',
            'direccion',
            'lindero_norte',
            'lindero_sur',
            'lindero_este',
            'lindero_oeste',
            'observaciones',
        ]
        widgets = {
            'estado': forms.Select(attrs={'class': INPUT_CLASS}),
            'municipio': forms.Select(attrs={'class': INPUT_CLASS}),
            'parroquia': forms.Select(attrs={'class': INPUT_CLASS}),
            'comuna': forms.Select(attrs={'class': INPUT_CLASS}),
            'tipo_documento': forms.Select(attrs={'class': INPUT_CLASS}),
            'titular': forms.Select(attrs={'class': INPUT_CLASS}),
            'oficina_registro_publico': forms.Select(
                attrs={'class': INPUT_CLASS},
            ),
            'nombre_libro': forms.TextInput(attrs={'class': INPUT_CLASS}),
            'numero_protocolo': forms.TextInput(attrs={'class': INPUT_CLASS}),
            'numero_tomo': forms.TextInput(attrs={'class': INPUT_CLASS}),
            'numero_folio': forms.TextInput(attrs={'class': INPUT_CLASS}),
            'fecha_registro': forms.DateInput(
                attrs={'class': INPUT_CLASS, 'type': 'date'},
                format='%Y-%m-%d',
            ),
            'superficie_m2': forms.NumberInput(
                attrs={'class': INPUT_CLASS, 'min': '0.01', 'step': '0.01'},
            ),
            'direccion': forms.Textarea(
                attrs={'class': INPUT_CLASS, 'rows': 3},
            ),
            'lindero_norte': forms.Textarea(
                attrs={'class': INPUT_CLASS, 'rows': 2},
            ),
            'lindero_sur': forms.Textarea(
                attrs={'class': INPUT_CLASS, 'rows': 2},
            ),
            'lindero_este': forms.Textarea(
                attrs={'class': INPUT_CLASS, 'rows': 2},
            ),
            'lindero_oeste': forms.Textarea(
                attrs={'class': INPUT_CLASS, 'rows': 2},
            ),
            'utm_zona': forms.NumberInput(
                attrs={'class': INPUT_CLASS, 'min': 1, 'max': 60, 'step': 1},
            ),
            'utm_este': forms.NumberInput(
                attrs={'class': INPUT_CLASS, 'min': 0, 'max': 1000000, 'step': '0.01'},
            ),
            'utm_norte': forms.NumberInput(
                attrs={
                    'class': INPUT_CLASS,
                    'min': 0,
                    'max': 10000000,
                    'step': '0.01',
                },
            ),
            'observaciones': forms.Textarea(
                attrs={'class': INPUT_CLASS, 'rows': 3},
            ),
            'archivos': MultipleFileInput(
                attrs={
                    'class': (
                        'absolute inset-0 z-20 h-full w-full cursor-pointer opacity-0'
                    ),
                    'accept': '.pdf,application/pdf',
                    'aria-label': 'Seleccionar uno o varios archivos PDF',
                },
            ),
        }
        labels = {
            'tipo_documento': 'Tipo de documento',
            'titular': 'Titular',
            'oficina_registro_publico': 'Oficina de Registro Público',
            'nombre_libro': 'Nombre del libro',
            'numero_protocolo': 'Número de protocolo',
            'numero_tomo': 'Número de tomo',
            'numero_folio': 'Número de folio',
            'superficie_m2': 'Superficie en metros cuadrados',
            'utm_zona': 'Zona UTM',
            'utm_este': 'Coordenada UTM Este (X)',
            'utm_norte': 'Coordenada UTM Norte (Y)',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        estado_id = self.data.get('estado') if self.is_bound else self.instance.estado_id
        municipio_id = (
            self.data.get('municipio') if self.is_bound else self.instance.municipio_id
        )
        parroquia_id = (
            self.data.get('parroquia') if self.is_bound else self.instance.parroquia_id
        )
        self.fields['estado'].queryset = Estado.objects.order_by('nombre')
        self.fields['municipio'].queryset = Municipio.objects.none()
        self.fields['parroquia'].queryset = Parroquia.objects.none()
        self.fields['comuna'].queryset = Comuna.objects.none()
        self.fields['oficina_registro_publico'].queryset = (
            OficinaRegistroPublico.objects.none()
        )
        self.fields['tipo_documento'].queryset = TipoDocumento.objects.filter(
            activo=True,
        )
        if estado_id:
            self.fields['municipio'].queryset = Municipio.objects.filter(
                estado_id=estado_id,
            ).order_by('nombre')
        if municipio_id:
            self.fields['parroquia'].queryset = Parroquia.objects.filter(
                municipio_id=municipio_id,
            ).order_by('nombre')
        if parroquia_id:
            self.fields['comuna'].queryset = Comuna.objects.filter(
                parroquia_id=parroquia_id,
            ).order_by('nombre')
            oficinas = OficinaRegistroPublico.objects.filter(
                parroquia_id=parroquia_id,
                activo=True,
            )
            if self.instance.pk and self.instance.oficina_registro_publico_id:
                oficinas = OficinaRegistroPublico.objects.filter(
                    Q(
                        pk=self.instance.oficina_registro_publico_id,
                        parroquia_id=parroquia_id,
                    )
                    | Q(parroquia_id=parroquia_id, activo=True)
                )
            self.fields['oficina_registro_publico'].queryset = oficinas.order_by(
                'nombre',
            )

        titulares = Titular.objects.filter(activo=True)
        if self.instance.pk:
            titulares = Titular.objects.filter(
                Q(pk=self.instance.titular_id) | Q(activo=True)
            )
            if self.instance.tipo_documento_id:
                self.fields['tipo_documento'].queryset = TipoDocumento.objects.filter(
                    Q(pk=self.instance.tipo_documento_id) | Q(activo=True)
                )
        self.fields['titular'].queryset = titulares.order_by('nombre')
        self.fields['tipo_documento'].queryset = (
            self.fields['tipo_documento'].queryset.order_by('nombre')
        )
        self.fields['oficina_registro_publico'].required = (
            not self.instance.pk
            or self.instance.oficina_registro_publico_id is not None
        )
        self.fields['tipo_documento'].required = (
            not self.instance.pk or self.instance.tipo_documento_id is not None
        )
        for field_name in ('nombre_libro', 'numero_folio'):
            self.fields[field_name].required = (
                not self.instance.pk or bool(getattr(self.instance, field_name))
            )
        self.fields['archivos'].widget.attrs.update(
                {
                    'class': (
                        'absolute inset-0 z-20 h-full w-full cursor-pointer opacity-0'
                    ),
                    'accept': '.pdf,application/pdf',
                    'multiple': True,
                },
        )
        if self.instance.pk:
            self.fields['archivos'].help_text = (
                'Los archivos nuevos se agregan al expediente. '
                'Cada PDF puede pesar hasta 5 MB.'
            )

    def clean_archivos(self):
        archivos = self.cleaned_data.get('archivos', [])
        if not self.instance.pk and not archivos:
            raise ValidationError('Adjunta al menos un archivo PDF.')
        return archivos


class TitularForm(forms.ModelForm):
    class Meta:
        model = Titular
        fields = ['nombre', 'activo']
        widgets = {
            'nombre': forms.TextInput(attrs={'class': INPUT_CLASS, 'autofocus': True}),
            'activo': forms.CheckboxInput(
                attrs={'class': 'h-4 w-4 rounded border-slate-300 text-intu-blue'},
            ),
        }
        labels = {
            'nombre': 'Nombre del titular',
        }


class OficinaRegistroPublicoForm(forms.ModelForm):
    estado = forms.ModelChoiceField(
        queryset=Estado.objects.none(),
        label='Estado',
        widget=forms.Select(attrs={'class': INPUT_CLASS}),
    )
    municipio = forms.ModelChoiceField(
        queryset=Municipio.objects.none(),
        label='Municipio',
        widget=forms.Select(attrs={'class': INPUT_CLASS}),
    )
    parroquia = forms.ModelChoiceField(
        queryset=Parroquia.objects.none(),
        label='Parroquia',
        widget=forms.Select(attrs={'class': INPUT_CLASS}),
    )

    class Meta:
        model = OficinaRegistroPublico
        fields = ['estado', 'municipio', 'parroquia', 'nombre', 'activo']
        widgets = {
            'nombre': forms.TextInput(
                attrs={'class': INPUT_CLASS, 'autofocus': True},
            ),
            'activo': forms.CheckboxInput(
                attrs={'class': 'h-4 w-4 rounded border-slate-300 text-intu-blue'},
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        estado_id = self.data.get('estado') if self.is_bound else None
        municipio_id = self.data.get('municipio') if self.is_bound else None
        parroquia_id = self.data.get('parroquia') if self.is_bound else None

        if self.instance.pk and not self.is_bound:
            parroquia = self.instance.parroquia
            municipio_id = parroquia.municipio_id
            estado_id = parroquia.municipio.estado_id
            parroquia_id = parroquia.pk
            self.initial.update({
                'estado': estado_id,
                'municipio': municipio_id,
                'parroquia': parroquia_id,
            })

        self.fields['estado'].queryset = Estado.objects.order_by('nombre')
        if estado_id:
            self.fields['municipio'].queryset = Municipio.objects.filter(
                estado_id=estado_id,
            ).order_by('nombre')
        if municipio_id:
            self.fields['parroquia'].queryset = Parroquia.objects.filter(
                municipio_id=municipio_id,
            ).order_by('nombre')


class TipoDocumentoForm(forms.ModelForm):
    class Meta:
        model = TipoDocumento
        fields = ['nombre', 'activo']
        widgets = {
            'nombre': forms.TextInput(attrs={'class': INPUT_CLASS, 'autofocus': True}),
            'activo': forms.CheckboxInput(
                attrs={'class': 'h-4 w-4 rounded border-slate-300 text-intu-blue'},
            ),
        }


class ExpedienteDashboardFilterForm(forms.Form):
    estado = forms.ModelChoiceField(
        queryset=Estado.objects.none(),
        required=False,
        empty_label='Todos los estados',
        widget=forms.Select(attrs={'class': INPUT_CLASS}),
    )
    titular = forms.ModelChoiceField(
        queryset=Titular.objects.none(),
        required=False,
        empty_label='Todos los titulares',
        widget=forms.Select(attrs={'class': INPUT_CLASS}),
    )
    tipo_documento = forms.ModelChoiceField(
        queryset=TipoDocumento.objects.none(),
        required=False,
        empty_label='Todos los tipos de documento',
        widget=forms.Select(attrs={'class': INPUT_CLASS}),
    )
    fecha_desde = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={'class': INPUT_CLASS, 'type': 'date'}),
    )
    fecha_hasta = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={'class': INPUT_CLASS, 'type': 'date'}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['estado'].queryset = Estado.objects.order_by('nombre')
        self.fields['tipo_documento'].queryset = TipoDocumento.objects.order_by('nombre')
        self.fields['titular'].queryset = Titular.objects.order_by('nombre')

    def clean(self):
        cleaned_data = super().clean()
        desde = cleaned_data.get('fecha_desde')
        hasta = cleaned_data.get('fecha_hasta')
        if desde and hasta and desde > hasta:
            self.add_error('fecha_hasta', 'La fecha final debe ser posterior a la inicial.')
        return cleaned_data
