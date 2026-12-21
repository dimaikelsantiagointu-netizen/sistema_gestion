from html import escape
from datetime import datetime
from decimal import Decimal, InvalidOperation
import logging
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import DataError, IntegrityError, transaction
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import (
    ParagraphStyle,
    getSampleStyleSheet,
)
from reportlab.lib.units import cm
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from apps.recibos.models import Recibo

from .forms import (
    DetalleFacturaFormSet,
    BuscarClientesForm,
    ClienteFacturaForm,
    CONDICIONES_PAGO_CHOICES,
    FiltroFacturasForm,
    FacturaForm,
    MAX_ITEMS_PER_FACTURA,
    MotivoFacturaForm,
    SeleccionarReciboForm,
    TipoItemFacturaForm,
)
from .models import (
    TIPO_ITEM_CATEGORIA_CHOICES,
    ClienteFactura,
    Factura,
    HistorialFactura,
    TipoItemFactura,
    etiqueta_alicuota_iva,
)
from .services import guardar_factura


logger = logging.getLogger(__name__)
ADMIN_ROLES = ('admin', 'superadmin')


def factura_admin_required(view_func):
    @login_required
    @wraps(view_func)
    def wrapped_view(request, *args, **kwargs):
        user = request.user
        if (
            (user.is_superuser or getattr(user, 'rol', None) in ADMIN_ROLES)
            and user.has_perm('users.ver_gestor_facturacion')
        ):
            return view_func(request, *args, **kwargs)
        raise PermissionDenied

    return wrapped_view


def _facturas_filtradas(form):
    facturas = Factura.objects.select_related('recibo_pago')
    if not form.is_valid():
        return facturas.filter(anulada=False)

    filtros = form.cleaned_data
    estado = filtros.get('estado_factura') or 'vigentes'
    if estado == 'vigentes':
        facturas = facturas.filter(anulada=False)
    elif estado == 'anuladas':
        facturas = facturas.filter(anulada=True)

    query = filtros.get('q', '').strip()
    if query:
        criteria = (
            Q(numero_factura__icontains=query)
            | Q(razon_social__icontains=query)
            | Q(rif__icontains=query)
        )
        if query.isdigit():
            criteria |= Q(recibo_pago__numero_recibo=int(query))
        facturas = facturas.filter(criteria)
    if filtros.get('fecha_desde'):
        facturas = facturas.filter(
            fecha_emision__gte=filtros['fecha_desde'],
        )
    if filtros.get('fecha_hasta'):
        facturas = facturas.filter(
            fecha_emision__lte=filtros['fecha_hasta'],
        )
    if filtros.get('condicion_pago'):
        facturas = facturas.filter(
            condiciones_pago=filtros['condicion_pago'],
        )
    if filtros.get('tipo_servicio'):
        facturas = facturas.filter(
            items__tipo_item__categoria=filtros['tipo_servicio'],
        ).distinct()
    if filtros.get('recibo') == 'si':
        facturas = facturas.filter(recibo_pago__isnull=False)
    elif filtros.get('recibo') == 'no':
        facturas = facturas.filter(recibo_pago__isnull=True)
    return facturas


@factura_admin_required
def lista_facturas(request):
    form = FiltroFacturasForm(request.GET or None)
    facturas = _facturas_filtradas(form)
    page_size = 10
    if form.is_valid():
        filtros = form.cleaned_data
        page_size = int(filtros.get('page_size') or 10)

    payment_counts = {
        row['condiciones_pago']: row['cantidad']
        for row in facturas.order_by().values('condiciones_pago').annotate(
            cantidad=Count('pk', distinct=True),
        )
    }
    payment_stats = [
        {
            'label': label,
            'cantidad': payment_counts.pop(value, 0),
        }
        for value, label in CONDICIONES_PAGO_CHOICES
    ]
    payment_stats.extend(
        {'label': label, 'cantidad': count}
        for label, count in payment_counts.items()
        if label
    )

    service_counts = {
        row['items__tipo_item__categoria']: row['cantidad']
        for row in facturas.order_by().values(
            'items__tipo_item__categoria',
        ).annotate(
            cantidad=Count('pk', distinct=True),
        )
    }
    service_stats = [
        {
            'label': label,
            'cantidad': service_counts.pop(category, 0),
        }
        for category, label in TIPO_ITEM_CATEGORIA_CHOICES
    ]
    unclassified_service_count = service_counts.get(None, 0)
    if unclassified_service_count:
        service_stats.append({
            'label': 'Sin tipo de servicio',
            'cantidad': unclassified_service_count,
        })

    total_facturas = facturas.count()
    paginator = Paginator(facturas.order_by('-fecha_emision', '-pk'), page_size)
    pagina = paginator.get_page(request.GET.get('page'))
    query_params = request.GET.copy()
    query_params.pop('page', None)
    return render(request, 'facturas/lista.html', {
        'form': form,
        'pagina': pagina,
        'page_range': paginator.get_elided_page_range(pagina.number),
        'query_string': query_params.urlencode(),
        'total_facturas': total_facturas,
        'facturas_por_condicion': payment_stats,
        'facturas_por_tipo': service_stats,
    })


def _filtros_exportacion(request):
    form = FiltroFacturasForm(request.GET or None)
    if not form.is_valid():
        messages.error(request, 'Corrige los filtros antes de exportar.')
        return None, redirect('facturacion:lista')
    return form, None


def _nombre_celda_excel(value):
    text = str(value or '')
    if text.startswith(('=', '+', '-', '@')):
        return f"'{text}"
    return text


def _total_formateado(total):
    formatted = f'{total:,.2f}'
    return formatted.replace(',', '\0').replace('.', ',').replace('\0', '.')


def _desglose_iva_presentacion(factura):
    desglose = factura.desglose_iva or {}
    filas = []
    for tasa_texto, importes in desglose.items():
        try:
            tasa = Decimal(tasa_texto)
            base = Decimal(importes['base'])
            iva = Decimal(importes['iva'])
        except (InvalidOperation, KeyError, TypeError, ValueError):
            continue
        filas.append({
            'tasa': tasa,
            'etiqueta': etiqueta_alicuota_iva(tasa),
            'base': base,
            'iva': iva,
            'exenta': tasa == 0,
        })
    filas.sort(key=lambda fila: fila['tasa'])
    tasas_gravadas = [fila for fila in filas if not fila['exenta']]
    return {
        'filas': filas,
        'mostrar_total_iva': len(tasas_gravadas) > 1,
        'tiene_desglose': bool(filas),
    }


HISTORIAL_CAMPOS = {
    'numero_factura': 'Número de factura',
    'fecha_emision': 'Fecha de emisión',
    'razon_social': 'Razón social',
    'rif': 'RIF o identificación',
    'domicilio_fiscal': 'Domicilio fiscal',
    'telefono': 'Teléfono',
    'condiciones_pago': 'Condiciones de pago',
    'subtotal': 'Subtotal',
    'iva': 'IVA total',
    'total': 'Total general',
    'base_exenta': 'Monto exento (0%)',
    'base_iva_8': 'Base imponible reducida (8%)',
    'monto_iva_8': 'IVA reducido (8%)',
    'base_iva_16': 'Base imponible general (16%)',
    'monto_iva_16': 'IVA general (16%)',
    'total_iva': 'Total IVA',
    'total_general': 'Total general',
    'anulada': 'Factura anulada',
    'monto_anticipo': 'Anticipo previo (dato histórico)',
    'tipo_item': 'Tipo de ítem',
    'cantidad': 'Cantidad',
    'descripcion': 'Descripción',
    'precio_unitario': 'Precio unitario',
    'tasa_iva': 'Tasa de IVA',
    'monto_total': 'Base del ítem',
    'monto_iva': 'IVA del ítem',
}
HISTORIAL_CAMPOS_ORDEN = (
    'numero_factura',
    'fecha_emision',
    'razon_social',
    'rif',
    'domicilio_fiscal',
    'telefono',
    'condiciones_pago',
    'subtotal',
    'iva',
    'total',
    'base_exenta',
    'base_iva_8',
    'monto_iva_8',
    'base_iva_16',
    'monto_iva_16',
    'total_iva',
    'total_general',
    'anulada',
    'monto_anticipo',
)
HISTORIAL_CAMPOS_MONETARIOS = {
    'subtotal',
    'iva',
    'total',
    'base_exenta',
    'base_iva_8',
    'monto_iva_8',
    'base_iva_16',
    'monto_iva_16',
    'total_iva',
    'total_general',
    'monto_anticipo',
    'precio_unitario',
    'monto_total',
    'monto_iva',
}


def _etiqueta_historial(campo):
    return HISTORIAL_CAMPOS.get(
        campo,
        campo.replace('_', ' ').capitalize(),
    )


def _valor_historial(campo, valor, tipos_items):
    if valor is None or valor == '':
        return 'No especificado'
    if campo in HISTORIAL_CAMPOS_MONETARIOS:
        try:
            return f'{_total_formateado(Decimal(str(valor)))} Bs.'
        except (InvalidOperation, TypeError, ValueError):
            return str(valor)
    if campo == 'fecha_emision':
        try:
            return datetime.strptime(str(valor), '%Y-%m-%d').strftime(
                '%d/%m/%Y',
            )
        except ValueError:
            return str(valor)
    if campo == 'condiciones_pago':
        return dict(CONDICIONES_PAGO_CHOICES).get(str(valor), str(valor))
    if campo == 'anulada':
        return 'Sí' if valor else 'No'
    if campo == 'tipo_item':
        return tipos_items.get(str(valor), 'Tipo de ítem no disponible')
    if campo == 'tasa_iva':
        try:
            tasa = Decimal(str(valor))
        except (InvalidOperation, TypeError, ValueError):
            return str(valor)
        return etiqueta_alicuota_iva(tasa)
    if isinstance(valor, dict):
        return '; '.join(
            f'{_etiqueta_historial(nombre)}: '
            f'{_valor_historial(nombre, contenido, tipos_items)}'
            for nombre, contenido in valor.items()
        )
    if isinstance(valor, list):
        return ', '.join(str(elemento) for elemento in valor)
    return str(valor)


def _campos_snapshot_historial(snapshot, tipos_items):
    if not isinstance(snapshot, dict):
        return [], [], False

    campos = [
        campo
        for campo in HISTORIAL_CAMPOS_ORDEN
        if campo in snapshot
    ]
    campos.extend(
        campo
        for campo in snapshot
        if campo not in HISTORIAL_CAMPOS_ORDEN and campo != 'items'
    )
    valores = [
        {
            'etiqueta': _etiqueta_historial(campo),
            'valor': _valor_historial(campo, snapshot[campo], tipos_items),
        }
        for campo in campos
    ]
    items = []
    for item in snapshot.get('items', []):
        if not isinstance(item, dict):
            continue
        items.append({
            'tipo': _valor_historial(
                'tipo_item',
                item.get('tipo_item'),
                tipos_items,
            ),
            'cantidad': _valor_historial(
                'cantidad',
                item.get('cantidad'),
                tipos_items,
            ),
            'descripcion': _valor_historial(
                'descripcion',
                item.get('descripcion'),
                tipos_items,
            ),
            'precio_unitario': _valor_historial(
                'precio_unitario',
                item.get('precio_unitario'),
                tipos_items,
            ),
            'base': _valor_historial(
                'monto_total',
                item.get('monto_total'),
                tipos_items,
            ),
            'tasa_iva': _valor_historial(
                'tasa_iva',
                item.get('tasa_iva'),
                tipos_items,
            ),
            'iva': _valor_historial(
                'monto_iva',
                item.get('monto_iva'),
                tipos_items,
            ),
            'mostrar_iva': 'monto_iva' in item,
        })
    return valores, items, any(item['mostrar_iva'] for item in items)


def _presentar_cambios_historial(cambios, tipos_items):
    if not isinstance(cambios, dict):
        return []

    antes = cambios.get('antes')
    despues = cambios.get('despues')
    es_snapshot = isinstance(despues, dict) and any(
        campo in despues
        for campo in ('numero_factura', 'fecha_emision', 'razon_social')
    )
    if es_snapshot:
        secciones = []
        if isinstance(antes, dict):
            campos_antes, items_antes, mostrar_iva_antes = _campos_snapshot_historial(
                antes,
                tipos_items,
            )
            secciones.append({
                'titulo': 'Antes del cambio',
                'campos': campos_antes,
                'items': items_antes,
                'mostrar_iva_items': mostrar_iva_antes,
            })
        campos_despues, items_despues, mostrar_iva_despues = _campos_snapshot_historial(
            despues,
            tipos_items,
        )
        secciones.append({
            'titulo': 'Datos registrados' if not secciones else 'Después del cambio',
            'campos': campos_despues,
            'items': items_despues,
            'mostrar_iva_items': mostrar_iva_despues,
        })
        return secciones

    campos = []
    comparaciones = []
    for campo, valor in cambios.items():
        etiqueta = _etiqueta_historial(campo)
        if isinstance(valor, dict) and (
            'antes' in valor or 'despues' in valor
        ):
            comparaciones.append({
                'etiqueta': etiqueta,
                'antes': _valor_historial(
                    campo,
                    valor.get('antes'),
                    tipos_items,
                ),
                'despues': _valor_historial(
                    campo,
                    valor.get('despues'),
                    tipos_items,
                ),
            })
        else:
            campos.append({
                'etiqueta': etiqueta,
                'valor': _valor_historial(campo, valor, tipos_items),
            })
    return [{
        'titulo': 'Cambios realizados',
        'campos': campos,
        'items': [],
        'comparaciones': comparaciones,
    }]


def _tipos_item_en_historial(historial):
    tipo_ids = set()
    for registro in historial:
        cambios = registro.cambios
        if not isinstance(cambios, dict):
            continue
        for snapshot in cambios.values():
            if not isinstance(snapshot, dict):
                continue
            for item in snapshot.get('items', []):
                if isinstance(item, dict) and item.get('tipo_item') is not None:
                    tipo_ids.add(item['tipo_item'])
    if not tipo_ids:
        return {}
    return {
        str(pk): nombre
        for pk, nombre in TipoItemFactura.objects.filter(
            pk__in=tipo_ids,
        ).values_list('pk', 'nombre_servicio')
    }


@factura_admin_required
@require_http_methods(['GET'])
def exportar_facturas_excel(request):
    form, error_response = _filtros_exportacion(request)
    if error_response:
        return error_response

    facturas = _facturas_filtradas(form)
    facturas = facturas.order_by('-fecha_emision', '-pk')
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Facturas'
    sheet.append([
        'Número de factura',
        'Fecha de emisión',
        'Cliente',
        'Identificación',
        'Monto total (Bs.)',
        'Condiciones de pago',
        'Estado',
    ])
    for cell in sheet[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill(
            start_color='17365D',
            end_color='17365D',
            fill_type='solid',
        )
        cell.alignment = Alignment(horizontal='center')

    for factura in facturas:
        sheet.append([
            _nombre_celda_excel(factura.numero_factura),
            factura.fecha_emision,
            _nombre_celda_excel(factura.razon_social),
            _nombre_celda_excel(factura.rif),
            factura.total_general,
            factura.get_condiciones_pago_display(),
            'Anulada' if factura.anulada else 'Vigente',
        ])
        sheet.cell(row=sheet.max_row, column=2).number_format = 'dd/mm/yyyy'
        sheet.cell(row=sheet.max_row, column=5).number_format = '#,##0.00'

    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = sheet.dimensions
    for column, width in {
        'A': 24,
        'B': 18,
        'C': 40,
        'D': 22,
        'E': 22,
        'F': 24,
        'G': 16,
    }.items():
        sheet.column_dimensions[column].width = width

    response = HttpResponse(
        content_type=(
            'application/vnd.openxmlformats-officedocument.'
            'spreadsheetml.sheet'
        ),
    )
    response['Content-Disposition'] = (
        f'attachment; filename="facturas_{timezone.localdate():%Y%m%d}.xlsx"'
    )
    workbook.save(response)
    return response


@factura_admin_required
@require_http_methods(['GET'])
def exportar_facturas_pdf(request):
    form, error_response = _filtros_exportacion(request)
    if error_response:
        return error_response

    filtros = form.cleaned_data
    facturas = _facturas_filtradas(form)
    facturas = list(
        facturas.order_by('-fecha_emision', '-pk'),
    )
    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = (
        f'attachment; filename="facturas_{timezone.localdate():%Y%m%d}.pdf"'
    )

    document = SimpleDocTemplate(
        response,
        pagesize=landscape(letter),
        leftMargin=30,
        rightMargin=30,
        topMargin=32,
        bottomMargin=32,
    )
    styles = getSampleStyleSheet()
    cell_style = ParagraphStyle(
        'InvoiceExportCell',
        parent=styles['BodyText'],
        fontSize=8,
        leading=10,
    )
    header_style = ParagraphStyle(
        'InvoiceExportHeader',
        parent=cell_style,
        textColor=colors.white,
        fontName='Helvetica-Bold',
    )
    story = [
        Paragraph('Listado de facturas', styles['Title']),
        Paragraph(
            'Generado: '
            f'{timezone.localtime(timezone.now()):%d/%m/%Y %H:%M}',
            styles['Normal'],
        ),
    ]
    fecha_desde = filtros.get('fecha_desde')
    fecha_hasta = filtros.get('fecha_hasta')
    if fecha_desde or fecha_hasta:
        rango = (
            f'Desde {fecha_desde:%d/%m/%Y}' if fecha_desde else ''
        )
        if fecha_hasta:
            rango = f'{rango} hasta {fecha_hasta:%d/%m/%Y}'.strip()
        story.append(Paragraph(escape(rango), styles['Normal']))
    story.append(Spacer(1, 14))

    headers = [
        'Número de factura',
        'Fecha',
        'Cliente',
        'Identificación',
        'Monto total (Bs.)',
        'Condiciones de pago',
        'Estado',
    ]
    rows = [[Paragraph(escape(label), header_style) for label in headers]]
    for factura in facturas:
        rows.append([
            Paragraph(escape(factura.numero_factura), cell_style),
            Paragraph(factura.fecha_emision.strftime('%d/%m/%Y'), cell_style),
            Paragraph(escape(factura.razon_social), cell_style),
            Paragraph(escape(factura.rif), cell_style),
            Paragraph(_total_formateado(factura.total_general), cell_style),
            Paragraph(escape(factura.get_condiciones_pago_display()), cell_style),
            Paragraph('Anulada' if factura.anulada else 'Vigente', cell_style),
        ])
    sin_resultados = not facturas
    if sin_resultados:
        rows.append([
            Paragraph(
                'No se encontraron facturas para los filtros seleccionados.',
                cell_style,
            ),
            '',
            '',
            '',
            '',
            '',
            '',
        ])

    table = Table(
        rows,
        colWidths=[100, 55, 180, 90, 90, 110, 70],
        repeatRows=1,
    )
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#17365D')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('ALIGN', (0, 0), (-1, 0), 'LEFT'),
        ('ALIGN', (-1, 1), (-1, -1), 'RIGHT'),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 8),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#CBD5E1')),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [
            colors.white,
            colors.HexColor('#F1F5F9'),
        ]),
        ('LEFTPADDING', (0, 0), (-1, -1), 6),
        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))
    if sin_resultados:
        table.setStyle(TableStyle([
            ('SPAN', (0, 1), (-1, 1)),
        ]))
    story.append(table)
    document.build(story)
    return response


@factura_admin_required
def seleccionar_recibo(request):
    form = SeleccionarReciboForm(request.GET or None)
    recibos = Recibo.objects.filter(
        anulado=False,
        facturas__isnull=True,
    ).order_by('-fecha_creacion', '-pk')
    if form.is_valid() and form.cleaned_data.get('q'):
        query = form.cleaned_data['q'].strip()
        criteria = (
            Q(nombre__icontains=query)
            | Q(rif_cedula_identidad__icontains=query)
        )
        if query.isdigit():
            criteria |= Q(numero_recibo=int(query))
        recibos = recibos.filter(criteria)
    pagina = Paginator(recibos, 10).get_page(request.GET.get('page'))
    return render(request, 'facturas/seleccionar_recibo.html', {
        'form': form,
        'pagina': pagina,
    })


@factura_admin_required
def lista_clientes(request):
    form = BuscarClientesForm(request.GET or None)
    clientes = ClienteFactura.objects.all()
    if form.is_valid():
        filtros = form.cleaned_data
        query = filtros.get('q', '').strip()
        if query:
            clientes = clientes.filter(
                Q(razon_social__icontains=query)
                | Q(rif__icontains=query)
                | Q(telefono__icontains=query)
                | Q(domicilio_fiscal__icontains=query)
            )
        for field in (
            'razon_social',
            'rif',
            'telefono',
            'domicilio_fiscal',
        ):
            value = filtros.get(field, '').strip()
            if value:
                clientes = clientes.filter(**{
                    f'{field}__icontains': value,
                })
    pagina = Paginator(clientes, 10).get_page(request.GET.get('page'))
    query_params = request.GET.copy()
    query_params.pop('page', None)
    return render(request, 'facturas/clientes_lista.html', {
        'form': form,
        'pagina': pagina,
        'query_string': query_params.urlencode(),
    })


@factura_admin_required
@require_http_methods(['GET', 'POST'])
def crear_cliente(request):
    form = ClienteFacturaForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Cliente registrado correctamente.')
        return redirect('facturacion:clientes')
    return render(request, 'facturas/cliente_formulario.html', {
        'form': form,
        'titulo': 'Registrar cliente',
    })


@factura_admin_required
@require_http_methods(['GET', 'POST'])
def editar_cliente(request, pk):
    cliente = get_object_or_404(ClienteFactura, pk=pk)
    form = ClienteFacturaForm(
        request.POST or None,
        request.FILES or None,
        instance=cliente,
    )
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Cliente actualizado correctamente.')
        return redirect('facturacion:clientes')
    return render(request, 'facturas/cliente_formulario.html', {
        'form': form,
        'titulo': 'Editar cliente',
        'cliente': cliente,
    })


@factura_admin_required
def descargar_rif_cliente(request, pk):
    cliente = get_object_or_404(ClienteFactura, pk=pk)
    if not cliente.documento_rif:
        raise Http404('El cliente no tiene un documento RIF.')
    if not cliente.documento_rif.storage.exists(cliente.documento_rif.name):
        raise Http404('El documento RIF no está disponible.')
    return FileResponse(
        cliente.documento_rif.open('rb'),
        as_attachment=True,
        filename=cliente.documento_rif.name.rsplit('/', 1)[-1],
    )


@factura_admin_required
def lista_tipos_items(request):
    return render(request, 'facturas/tipos_items_lista.html', {
        'tipos_items': TipoItemFactura.objects.all(),
    })


@factura_admin_required
@require_http_methods(['GET', 'POST'])
def crear_tipo_item(request):
    form = TipoItemFacturaForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Tipo de ítem registrado correctamente.')
        return redirect('facturacion:tipos_items')
    return render(request, 'facturas/tipo_item_formulario.html', {
        'form': form,
        'titulo': 'Registrar tipo de ítem',
    })


@factura_admin_required
@require_http_methods(['GET', 'POST'])
def editar_tipo_item(request, pk):
    tipo_item = get_object_or_404(TipoItemFactura, pk=pk)
    form = TipoItemFacturaForm(request.POST or None, instance=tipo_item)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Tipo de ítem actualizado correctamente.')
        return redirect('facturacion:tipos_items')
    return render(request, 'facturas/tipo_item_formulario.html', {
        'form': form,
        'titulo': 'Editar tipo de ítem',
        'tipo_item': tipo_item,
    })


def _render_factura_form(
    request,
    form,
    formset,
    titulo,
    factura=None,
    source_receipt=None,
    source_client=None,
):
    return render(request, 'facturas/formulario.html', {
        'form': form,
        'formset': formset,
        'titulo': titulo,
        'factura': factura,
        'source_client': source_client,
        'tipos_items_data': [
            {
                'id': str(tipo.pk),
                'nombre': tipo.nombre_servicio,
                'tasa_iva': str(tipo.tasa_iva),
            }
            for tipo in TipoItemFactura.objects.all()
        ],
        'source_receipt': source_receipt or (
            factura.recibo_pago
            if factura and factura.recibo_pago_id
            else form.cleaned_data.get('recibo_pago')
            if form.is_bound and hasattr(form, 'cleaned_data')
            else None
        ),
    })


def _guardar_y_responder(request, form, formset):
    try:
        factura = guardar_factura(form, formset, request.user)
    except ValidationError as exc:
        logger.info('Validación impidió guardar una factura: %s', exc)
        if hasattr(exc, 'message_dict'):
            for field, errors in exc.message_dict.items():
                form.add_error(field if field in form.fields else None, errors)
        else:
            form.add_error(None, exc)
        return None
    except DataError:
        logger.exception('Un dato excedió el formato admitido al guardar la factura.')
        messages.error(
            request,
            'Uno de los datos excede el tamaño o rango admitido. Revisa los '
            'campos y los valores de los ítems antes de volver a guardar.',
        )
        return None
    except IntegrityError as exc:
        logger.exception('Conflicto de integridad al guardar la factura.')
        cause = exc.__cause__
        diagnostics = getattr(cause, 'diag', None)
        column_name = getattr(diagnostics, 'column_name', None)
        constraint_name = getattr(diagnostics, 'constraint_name', None)
        if column_name == 'monto_anticipo':
            message = (
                'La base de datos aún tiene pendiente la migración que '
                'elimina el campo de monto de anticipo. Aplica las '
                'migraciones de Facturación y vuelve a intentar.'
            )
        elif constraint_name == 'facturacion_un_recibo_por_factura':
            message = (
                'El recibo seleccionado ya está asociado a otra factura. '
                'Actualiza la selección e inténtalo nuevamente.'
            )
        elif constraint_name == 'facturacion_factura_numero_factura_key':
            message = (
                'El número de factura ya existe. Actualiza la secuencia de '
                'facturación antes de volver a intentarlo.'
            )
        else:
            message = (
                'La factura entra en conflicto con un registro existente. '
                'Verifica que el recibo y el número de factura no estén '
                'duplicados.'
            )
        messages.error(request, message)
        return None
    return factura


@factura_admin_required
@require_http_methods(['GET', 'POST'])
def crear_factura(request):
    receipt_prefill = None
    client_prefill = None
    if request.method == 'GET' and request.GET.get('recibo'):
        receipt_id = request.GET['recibo']
        if receipt_id.isdecimal():
            receipt_prefill = Recibo.objects.filter(
                pk=receipt_id,
                anulado=False,
                facturas__isnull=True,
            ).first()
        if receipt_prefill is None:
            messages.warning(
                request,
                'El recibo no está disponible para asociarlo a una factura.',
            )
    elif request.GET.get('cliente'):
        client_id = request.GET['cliente']
        if client_id.isdecimal():
            client_prefill = ClienteFactura.objects.filter(pk=client_id).first()
        if client_prefill is None:
            messages.warning(
                request,
                'El cliente seleccionado no está disponible.',
            )

    form = FacturaForm(
        request.POST or None,
        receipt_prefill=receipt_prefill,
        client_prefill=client_prefill,
    )
    formset = DetalleFacturaFormSet(
        request.POST or None,
        instance=form.instance,
        prefix='items',
    )
    if request.method == 'POST' and form.is_valid() and formset.is_valid():
        factura = _guardar_y_responder(request, form, formset)
        if factura is not None:
            messages.success(
                request,
                f'Factura {factura.numero_factura} registrada correctamente.',
            )
            return redirect('facturacion:detalle', pk=factura.pk)
    return _render_factura_form(
        request,
        form,
        formset,
        'Registrar factura',
        source_receipt=receipt_prefill,
        source_client=client_prefill,
    )


@factura_admin_required
def detalle_factura(request, pk):
    factura = get_object_or_404(
        Factura.objects.select_related(
            'creado_por',
            'actualizado_por',
            'anulada_por',
            'recibo_pago',
        ).prefetch_related(
            'items',
            'historial__usuario',
        ),
        pk=pk,
    )
    historial = list(factura.historial.all())
    for item in factura.items.all():
        item.alicuota_iva = etiqueta_alicuota_iva(item.tasa_iva)
    tipos_items = _tipos_item_en_historial(historial)
    for registro in historial:
        registro.cambios_legibles = _presentar_cambios_historial(
            registro.cambios,
            tipos_items,
        )
    return render(request, 'facturas/detalle.html', {
        'factura': factura,
        'desglose_iva': _desglose_iva_presentacion(factura),
        'historial': historial,
        'motivo_form': MotivoFacturaForm(),
    })


@factura_admin_required
@require_http_methods(['GET', 'POST'])
def editar_factura(request, pk):
    factura = get_object_or_404(Factura, pk=pk)
    if factura.anulada:
        messages.error(request, 'No se puede editar una factura anulada.')
        return redirect('facturacion:detalle', pk=factura.pk)
    form = FacturaForm(
        request.POST or None,
        instance=factura,
    )
    formset = DetalleFacturaFormSet(
        request.POST or None,
        instance=factura,
        prefix='items',
    )
    if request.method == 'POST' and form.is_valid() and formset.is_valid():
        factura = _guardar_y_responder(request, form, formset)
        if factura is not None:
            messages.success(request, 'Factura actualizada correctamente.')
            return redirect('facturacion:detalle', pk=factura.pk)
    return _render_factura_form(
        request,
        form,
        formset,
        'Editar factura',
        factura,
    )


@factura_admin_required
@require_http_methods(['POST'])
def anular_factura(request, pk):
    form = MotivoFacturaForm(request.POST)
    if not form.is_valid():
        messages.error(request, 'Indica un motivo válido para anular la factura.')
        return redirect('facturacion:detalle', pk=pk)

    with transaction.atomic():
        factura = get_object_or_404(
            Factura.objects.select_for_update(),
            pk=pk,
        )
        if factura.anulada:
            messages.error(request, 'La factura ya está anulada.')
            return redirect('facturacion:detalle', pk=pk)
        factura.anulada = True
        factura.fecha_anulacion = timezone.now()
        factura.anulada_por = request.user
        factura.motivo_anulacion = form.cleaned_data['motivo']
        factura.actualizado_por = request.user
        factura.save(update_fields=[
            'anulada',
            'fecha_anulacion',
            'anulada_por',
            'motivo_anulacion',
            'actualizado_por',
            'fecha_actualizacion',
        ])
        HistorialFactura.objects.create(
            factura=factura,
            usuario=request.user,
            accion='anulada',
            motivo=form.cleaned_data['motivo'],
            cambios={'anulada': {'antes': False, 'despues': True}},
        )
    messages.success(request, 'Factura anulada; se conservó su número e historial.')
    return redirect('facturacion:detalle', pk=pk)


@factura_admin_required
def imprimir_factura(request, pk):
    factura = get_object_or_404(
        Factura.objects.select_related('recibo_pago').prefetch_related('items'),
        pk=pk,
    )
    items = list(factura.items.all())
    if len(items) > MAX_ITEMS_PER_FACTURA:
        messages.error(
            request,
            'No se puede imprimir esta factura: supera el límite de '
            f'{MAX_ITEMS_PER_FACTURA} ítems. Edita el detalle para continuar.',
        )
        return redirect('facturacion:detalle', pk=factura.pk)

    left_margin = 1.3 * cm
    right_margin = 1.3 * cm
    available_width = letter[0] - left_margin - right_margin
    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = (
        f'inline; filename="factura_{factura.pk}.pdf"'
    )
    document = SimpleDocTemplate(
        response,
        pagesize=letter,
        leftMargin=left_margin,
        rightMargin=right_margin,
        topMargin=2.4 * cm,
        bottomMargin=3.7 * cm,
        title='',
        author='',
    )

    styles = getSampleStyleSheet()
    body_style = ParagraphStyle(
        'FacturaBody',
        parent=styles['BodyText'],
        fontName='Helvetica',
        fontSize=8,
        leading=10,
        spaceAfter=0,
        spaceBefore=0,
    )
    label_style = ParagraphStyle(
        'FacturaLabel',
        parent=body_style,
        fontName='Helvetica-Bold',
    )
    centered_style = ParagraphStyle(
        'FacturaCentered',
        parent=body_style,
        alignment=TA_CENTER,
    )
    right_style = ParagraphStyle(
        'FacturaRight',
        parent=body_style,
        alignment=TA_RIGHT,
    )
    header_style = ParagraphStyle(
        'FacturaTableHeader',
        parent=label_style,
        alignment=TA_CENTER,
    )

    def cell(value, style=body_style):
        text = '' if value is None else str(value)
        return Paragraph(escape(text), style)

    # Ajustamos el primer ancho al 13% para que "Teléfono:" quepa sin cortarse
    detail_widths = [
        available_width * 0.13,
        available_width * 0.35,
        available_width * 0.16,
        available_width * 0.18,
        available_width * 0.18,
    ]
    rows = [
        [
            cell('Factura Nro.:', label_style),
            cell(factura.numero_factura),
            cell('Fecha:', label_style),
            cell(factura.fecha_emision.strftime('%d/%m/%Y')),
            '',
        ],
        [
            cell('Nombre o Razón Social:', label_style),
            '',
            cell(factura.razon_social),
            '',
            '',
        ],
        [
            cell('Identificación:', label_style),
            '',
            cell(factura.rif),
            '',
            '',
        ],
        [
            cell('Domicilio Fiscal:', label_style),
            '',
            cell(factura.domicilio_fiscal),
            '',
            '',
        ],
        [
            cell('Teléfono:', label_style),
            cell(factura.telefono),
            cell('Condiciones de pago:', label_style),
            cell(factura.get_condiciones_pago_display()),
            '',
        ],
    ]
    if factura.anulada:
        rows.append([
            cell('Estado:', label_style),
            cell('ANULADA'),
            cell('Motivo:', label_style),
            cell(factura.motivo_anulacion),
            '',
        ])
    item_header_row = len(rows)
    rows.append([
        cell('Cantidad', header_style),
        cell('Descripción', header_style),
        cell('Alícuota IVA', header_style),
        cell('Precio Unitario', header_style),
        cell('Base', header_style),
    ])
    first_item_row = len(rows)
    for item in items:
        quantity = format(item.cantidad.normalize(), 'f')
        rows.append([
            cell(quantity, centered_style),
            cell(item.descripcion, centered_style),
            cell(etiqueta_alicuota_iva(item.tasa_iva), centered_style),
            cell(_total_formateado(item.precio_unitario), right_style),
            cell(_total_formateado(item.monto_total), right_style),
        ])
    for _ in range(MAX_ITEMS_PER_FACTURA - len(items)):
        rows.append([
            Spacer(1, 10),
            Spacer(1, 10),
            Spacer(1, 10),
            Spacer(1, 10),
            Spacer(1, 10),
        ])
    last_item_row = len(rows) - 1
    totals_start_row = len(rows)

    signature_table = Table(
        [[cell('Firma', centered_style)]],
        colWidths=[sum(detail_widths[:2]) * 0.65],
    )
    signature_table.setStyle(TableStyle([
        ('LINEABOVE', (0, 0), (-1, 0), 0.75, colors.black),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
    ]))
    rows.append([
        signature_table,
        '',
        cell('Subtotal', label_style),
        cell(_total_formateado(factura.subtotal), right_style),
        '',
    ])
    desglose_iva = _desglose_iva_presentacion(factura)
    if desglose_iva['tiene_desglose']:
        for fila in desglose_iva['filas']:
            if fila['exenta']:
                etiqueta = 'Monto exento (0%)'
                monto = fila['base']
            else:
                etiqueta = f"IVA {fila['etiqueta']}"
                monto = fila['iva']
            rows.append([
                '',
                '',
                cell(etiqueta, label_style),
                cell(_total_formateado(monto), right_style),
                '',
            ])
        if desglose_iva['mostrar_total_iva']:
            rows.append([
                '',
                '',
                cell('Total IVA', label_style),
                cell(_total_formateado(factura.total_iva), right_style),
                '',
            ])
    elif factura.total_iva:
        rows.append([
            '',
            '',
            cell('IVA total', label_style),
            cell(_total_formateado(factura.total_iva), right_style),
            '',
        ])
    rows.append([
        '',
        '',
        cell('Total general (Bs.)', label_style),
        cell(_total_formateado(factura.total_general), right_style),
        '',
    ])

    table = Table(rows, colWidths=detail_widths)
    table_style = [
        ('GRID', (0, 0), (-1, -1), 0.75, colors.black),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        # Elimina la columna extra al lado de la fecha
        ('SPAN', (3, 0), (4, 0)),
        # Filas de cliente ocupan cols 2 a 4
        ('SPAN', (0, 1), (1, 1)),
        ('SPAN', (2, 1), (4, 1)),
        ('SPAN', (0, 2), (1, 2)),
        ('SPAN', (2, 2), (4, 2)),
        ('SPAN', (0, 3), (1, 3)),
        ('SPAN', (2, 3), (4, 3)),
        # Fila Teléfono / Condiciones: valor condiciones en cols 3-4
        ('SPAN', (3, 4), (4, 4)),
        ('ALIGN', (0, item_header_row), (-1, item_header_row), 'CENTER'),
        ('ALIGN', (0, first_item_row), (2, last_item_row), 'CENTER'),
        ('ALIGN', (3, first_item_row), (4, last_item_row), 'RIGHT'),
        ('SPAN', (0, totals_start_row), (1, len(rows) - 1)),
        ('LINEABOVE', (0, totals_start_row), (0, totals_start_row), 0.75, colors.black),
        ('VALIGN', (0, totals_start_row), (1, len(rows) - 1), 'BOTTOM'),
    ]
    for row_index in range(totals_start_row, len(rows)):
        table_style.append(('SPAN', (3, row_index), (4, row_index)))
    table.setStyle(TableStyle(table_style))
    document.build([table])
    return response