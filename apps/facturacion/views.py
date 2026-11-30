import logging
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import DataError, IntegrityError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from apps.recibos.models import Recibo

from .forms import (
    DetalleFacturaFormSet,
    FiltroFacturasForm,
    FacturaForm,
    SeleccionarReciboForm,
)
from .models import Factura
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


@factura_admin_required
def lista_facturas(request):
    form = FiltroFacturasForm(request.GET or None)
    facturas = Factura.objects.select_related('recibo_pago')
    page_size = 10
    if form.is_valid():
        filtros = form.cleaned_data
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
        if filtros.get('recibo') == 'si':
            facturas = facturas.filter(recibo_pago__isnull=False)
        elif filtros.get('recibo') == 'no':
            facturas = facturas.filter(recibo_pago__isnull=True)
        page_size = int(filtros.get('page_size') or 10)

    paginator = Paginator(facturas.order_by('-fecha_emision', '-pk'), page_size)
    pagina = paginator.get_page(request.GET.get('page'))
    query_params = request.GET.copy()
    query_params.pop('page', None)
    return render(request, 'facturas/lista.html', {
        'form': form,
        'pagina': pagina,
        'page_range': paginator.get_elided_page_range(pagina.number),
        'query_string': query_params.urlencode(),
    })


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


def _render_factura_form(
    request,
    form,
    formset,
    titulo,
    factura=None,
    source_receipt=None,
):
    return render(request, 'facturas/formulario.html', {
        'form': form,
        'formset': formset,
        'titulo': titulo,
        'factura': factura,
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
        factura = guardar_factura(form, formset)
    except (DataError, IntegrityError, ValidationError):
        logger.exception('No se pudo guardar la factura.')
        messages.error(
            request,
            'No fue posible guardar la factura. Verifica los datos e inténtalo nuevamente.',
        )
        return None
    return factura


@factura_admin_required
@require_http_methods(['GET', 'POST'])
def crear_factura(request):
    receipt_prefill = None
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

    form = FacturaForm(
        request.POST or None,
        receipt_prefill=receipt_prefill,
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
    )


@factura_admin_required
def detalle_factura(request, pk):
    factura = get_object_or_404(
        Factura.objects.select_related('recibo_pago').prefetch_related('items'),
        pk=pk,
    )
    return render(request, 'facturas/detalle.html', {'factura': factura})


@factura_admin_required
@require_http_methods(['GET', 'POST'])
def editar_factura(request, pk):
    factura = get_object_or_404(Factura, pk=pk)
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
def imprimir_factura(request, pk):
    factura = get_object_or_404(
        Factura.objects.select_related('recibo_pago').prefetch_related('items'),
        pk=pk,
    )
    items = list(factura.items.all())
    return render(request, 'facturas/factura_imprimir.html', {
        'factura': factura,
        'items': items,
        'filas_vacias': range(max(0, 10 - len(items))),
    })
