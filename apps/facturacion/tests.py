import base64
import re
import zlib
from io import BytesIO
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from openpyxl import load_workbook

from apps.recibos.models import Recibo

from .forms import (
    CONDICIONES_PAGO_CHOICES,
    DetalleFacturaForm,
    DetalleFacturaFormSet,
    FacturaForm,
    MAX_ITEMS_PER_FACTURA,
)
from .models import (
    ClienteFactura,
    DetalleFactura,
    Factura,
    MAX_DESCRIPTION_LENGTH,
    SecuenciaFactura,
    TipoItemFactura,
    calcular_desglose_iva,
    etiqueta_alicuota_iva,
)
from .services import generar_numero_factura


def extraer_texto_pdf(contenido):
    streams = re.findall(
        rb'stream\r?\n(.*?)endstream',
        contenido,
        re.DOTALL,
    )
    return b''.join(
        zlib.decompress(base64.a85decode(stream, adobe=True))
        for stream in streams
    )


class FacturacionTests(TestCase):
    def crear_usuario(self, username, rol='user', superuser=False):
        if superuser:
            return get_user_model().objects.create_superuser(
                username=username,
                email=f'{username}@example.com',
                password='test-password',
            )
        user = get_user_model().objects.create_user(
            username=username,
            password='test-password',
            rol=rol,
        )
        if rol in ('admin', 'superadmin'):
            permission = Permission.objects.get(
                content_type__app_label='users',
                codename='ver_gestor_facturacion',
            )
            user.user_permissions.add(permission)
        return user

    def crear_recibo(self, **overrides):
        data = {
            'estado': 'Lara',
            'nombre': 'Cliente de prueba',
            'rif_cedula_identidad': 'J-12345678-9',
            'direccion_inmueble': 'Dirección del inmueble',
            'ente_liquidado': 'INTU',
            'gastos_administrativos': Decimal('100.00'),
            'tasa_dia': Decimal('1.0000'),
            'total_monto_bs': Decimal('100.00'),
            'fecha': '2026-11-29',
            'concepto': 'Servicio institucional',
        }
        data.update(overrides)
        return Recibo.objects.create(**data)

    def datos_factura(self, **overrides):
        tipo_item, _ = TipoItemFactura.objects.get_or_create(
            categoria='servicios',
            nombre_servicio='Servicio de prueba',
            defaults={'tasa_iva': Decimal('16.00')},
        )
        data = {
            'fecha_emision': '2026-11-29',
            'razon_social': 'Cliente de prueba',
            'tipo_identificacion': 'J',
            'rif': '12345678-9',
            'tiene_recibo': 'no',
            'usar_cliente': 'no',
            'cliente_existente': '',
            'domicilio_fiscal': 'Domicilio fiscal de prueba',
            'telefono': '555-0100',
            'condiciones_pago': 'credito',
            'recibo_pago': '',
            'items-TOTAL_FORMS': '1',
            'items-INITIAL_FORMS': '0',
            'items-MIN_NUM_FORMS': '1',
            'items-MAX_NUM_FORMS': '1000',
            'items-0-tipo_item': str(tipo_item.pk),
            'items-0-cantidad': '1.50',
            'items-0-descripcion': 'Servicio de prueba',
            'items-0-precio_unitario': '0.03',
        }
        data.update(overrides)
        return data

    def test_only_admin_roles_can_access_facturacion(self):
        standard_user = self.crear_usuario('standard-user')
        permission = Permission.objects.get(
            content_type__app_label='users',
            codename='ver_gestor_facturacion',
        )
        standard_user.user_permissions.add(permission)
        self.client.force_login(standard_user)
        self.assertEqual(
            403,
            self.client.get(reverse('facturacion:lista')).status_code,
        )
        self.assertEqual(
            403,
            self.client.get(reverse('facturacion:tipos_items')).status_code,
        )

        self.client.force_login(self.crear_usuario('admin-user', rol='admin'))
        self.assertEqual(
            200,
            self.client.get(reverse('facturacion:lista')).status_code,
        )
        self.assertEqual(
            200,
            self.client.get(reverse('facturacion:tipos_items')).status_code,
        )

    def test_admin_requires_facturacion_module_permission(self):
        admin = get_user_model().objects.create_user(
            username='admin-without-facturacion',
            password='test-password',
            rol='admin',
        )
        self.client.force_login(admin)

        self.assertEqual(
            403,
            self.client.get(reverse('facturacion:lista')).status_code,
        )

        self.client.force_login(self.crear_usuario('super-admin', superuser=True))
        self.assertEqual(
            200,
            self.client.get(reverse('facturacion:lista')).status_code,
        )

    def test_invoice_list_filters_and_preserves_filters_while_paginating(self):
        for index in range(12):
            Factura.objects.create(
                numero_factura=f'FAC-2026-{index + 1:06d}',
                razon_social=f'Cliente de prueba {index + 1}',
                rif='J-12345678-9',
                domicilio_fiscal='Domicilio fiscal de prueba',
                telefono='555-0100',
                condiciones_pago='credito',
            )
        self.client.force_login(
            self.crear_usuario('list-admin', rol='admin'),
        )

        response = self.client.get(
            reverse('facturacion:lista'),
            {
                'q': 'Cliente de prueba',
                'recibo': 'no',
                'page_size': '10',
                'page': '2',
            },
        )

        self.assertEqual(200, response.status_code)
        self.assertEqual(12, response.context['pagina'].paginator.count)
        self.assertEqual(2, len(response.context['pagina'].object_list))
        self.assertContains(response, 'FAC-2026-000002')
        self.assertContains(response, 'q=Cliente+de+prueba')
        self.assertContains(response, 'recibo=no')
        self.assertContains(response, 'page_size=10')
        self.assertContains(response, 'page=1')

    def test_invoice_exports_include_all_matching_dates(self):
        for number, date, name, total in (
            ('EXPORT-001', '2026-11-01', 'Cliente uno', Decimal('123.45')),
            ('EXPORT-002', '2026-11-30', 'Cliente dos', Decimal('678.90')),
            ('EXPORT-003', '2026-12-01', 'Cliente fuera', Decimal('50.00')),
        ):
            Factura.objects.create(
                numero_factura=number,
                fecha_emision=date,
                razon_social=name,
                rif='J-12345678-9',
                domicilio_fiscal='Domicilio de exportación',
                telefono='555-0100',
                condiciones_pago='credito',
                total_general=total,
            )

        self.client.force_login(
            self.crear_usuario('export-admin', rol='admin'),
        )
        filters = {
            'fecha_desde': '2026-11-01',
            'fecha_hasta': '2026-11-30',
        }

        dashboard = self.client.get(reverse('facturacion:lista'), filters)
        self.assertEqual(200, dashboard.status_code)
        self.assertContains(
            dashboard,
            f'formaction="{reverse("facturacion:exportar_excel")}"',
        )
        self.assertContains(
            dashboard,
            f'formaction="{reverse("facturacion:exportar_pdf")}"',
        )
        self.assertContains(
            dashboard,
            f'formaction="{reverse("facturacion:exportar_excel")}" '
            'formmethod="get" formtarget="_blank"',
        )

        excel_response = self.client.get(
            reverse('facturacion:exportar_excel'),
            filters,
        )
        self.assertEqual(200, excel_response.status_code)
        self.assertEqual(
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            excel_response['Content-Type'],
        )
        workbook = load_workbook(BytesIO(excel_response.content))
        rows = list(workbook.active.values)
        self.assertEqual(
            (
                'Número de factura',
                'Fecha de emisión',
                'Cliente',
                'Identificación',
                'Monto total (Bs.)',
                'Condiciones de pago',
                'Estado',
            ),
            rows[0],
        )
        self.assertEqual(
            {'EXPORT-001', 'EXPORT-002'},
            {row[0] for row in rows[1:]},
        )
        self.assertNotIn('EXPORT-003', {row[0] for row in rows[1:]})
        totals_by_number = {row[0]: row[4] for row in rows[1:]}
        self.assertEqual(123.45, totals_by_number['EXPORT-001'])
        self.assertEqual('Crédito', rows[1][5])
        self.assertNotIn('Anticipo (Bs.)', rows[0])
        self.assertNotIn('Saldo pendiente (Bs.)', rows[0])

        pdf_response = self.client.get(
            reverse('facturacion:exportar_pdf'),
            filters,
        )
        self.assertEqual(200, pdf_response.status_code)
        self.assertEqual('application/pdf', pdf_response['Content-Type'])
        self.assertTrue(pdf_response.content.startswith(b'%PDF'))
        self.assertIn('facturas_', pdf_response['Content-Disposition'])
        pdf_text = extraer_texto_pdf(pdf_response.content)
        self.assertIn(b'EXPORT-001', pdf_text)
        self.assertIn(b'Cliente uno', pdf_text)
        self.assertIn(b'123,45', pdf_text)
        self.assertNotIn(b'EXPORT-003', pdf_text)

    def test_invoice_dashboard_summarizes_unique_invoices_with_date_filters(self):
        service_type = TipoItemFactura.objects.create(
            categoria='servicios',
            nombre_servicio='Servicio para resumen',
            tasa_iva=Decimal('16.00'),
        )
        sale_type = TipoItemFactura.objects.create(
            categoria='venta',
            nombre_servicio='Venta para resumen',
            tasa_iva=Decimal('8.00'),
        )

        def create_invoice(number, date, payment_condition):
            return Factura.objects.create(
                numero_factura=number,
                fecha_emision=date,
                razon_social='Cliente de resumen',
                rif='J-12345678-9',
                domicilio_fiscal='Domicilio de resumen',
                telefono='555-0100',
                condiciones_pago=payment_condition,
            )

        service_invoice = create_invoice(
            'DASH-001',
            '2026-11-10',
            'credito',
        )
        for item_type, description in (
            (service_type, 'Servicio uno'),
            (service_type, 'Servicio dos'),
            (sale_type, 'Venta uno'),
        ):
            DetalleFactura.objects.create(
                factura=service_invoice,
                tipo_item=item_type,
                cantidad=Decimal('1.00'),
                descripcion=description,
                precio_unitario=Decimal('10.00'),
            )

        sale_invoice = create_invoice(
            'DASH-002',
            '2026-11-25',
            'de_contado',
        )
        DetalleFactura.objects.create(
            factura=sale_invoice,
            tipo_item=sale_type,
            cantidad=Decimal('1.00'),
            descripcion='Venta dos',
            precio_unitario=Decimal('10.00'),
        )

        out_of_range_invoice = create_invoice(
            'DASH-003',
            '2026-12-01',
            'anticipo',
        )
        DetalleFactura.objects.create(
            factura=out_of_range_invoice,
            tipo_item=service_type,
            cantidad=Decimal('1.00'),
            descripcion='Servicio fuera del rango',
            precio_unitario=Decimal('10.00'),
        )

        self.client.force_login(
            self.crear_usuario('dashboard-admin', rol='admin'),
        )
        response = self.client.get(
            reverse('facturacion:lista'),
            {
                'fecha_desde': '2026-11-01',
                'fecha_hasta': '2026-11-30',
            },
        )

        self.assertEqual(200, response.status_code)
        self.assertEqual(2, response.context['total_facturas'])
        self.assertEqual(
            {
                'Crédito': 1,
                'De contado': 1,
                'Pago Anticipado': 0,
            },
            {
                item['label']: item['cantidad']
                for item in response.context['facturas_por_condicion']
            },
        )
        self.assertNotContains(response, 'Sin especificar')
        self.assertEqual(
            {
                'Servicios': 1,
                'Venta': 2,
                'Arrendamiento': 0,
            },
            {
                item['label']: item['cantidad']
                for item in response.context['facturas_por_tipo']
            },
        )

    def test_dashboard_can_filter_by_payment_and_service_type(self):
        service_type = TipoItemFactura.objects.create(
            categoria='servicios',
            nombre_servicio='Servicio para filtrar',
            tasa_iva=Decimal('16.00'),
        )
        sale_type = TipoItemFactura.objects.create(
            categoria='venta',
            nombre_servicio='Venta para filtrar',
            tasa_iva=Decimal('8.00'),
        )

        def create_invoice(number, payment_condition):
            return Factura.objects.create(
                numero_factura=number,
                razon_social='Cliente de filtros',
                rif='J-12345678-9',
                domicilio_fiscal='Domicilio de filtros',
                telefono='555-0100',
                condiciones_pago=payment_condition,
            )

        credit_service_invoice = create_invoice('FILTER-001', 'credito')
        for description in ('Servicio uno', 'Servicio dos'):
            DetalleFactura.objects.create(
                factura=credit_service_invoice,
                tipo_item=service_type,
                cantidad=Decimal('1.00'),
                descripcion=description,
                precio_unitario=Decimal('10.00'),
            )

        credit_sale_invoice = create_invoice('FILTER-002', 'credito')
        DetalleFactura.objects.create(
            factura=credit_sale_invoice,
            tipo_item=sale_type,
            cantidad=Decimal('1.00'),
            descripcion='Venta',
            precio_unitario=Decimal('10.00'),
        )

        cash_service_invoice = create_invoice('FILTER-003', 'de_contado')
        DetalleFactura.objects.create(
            factura=cash_service_invoice,
            tipo_item=service_type,
            cantidad=Decimal('1.00'),
            descripcion='Servicio de contado',
            precio_unitario=Decimal('10.00'),
        )

        self.client.force_login(
            self.crear_usuario('dashboard-filter-admin', rol='admin'),
        )
        response = self.client.get(
            reverse('facturacion:lista'),
            {
                'condicion_pago': 'credito',
                'tipo_servicio': 'servicios',
            },
        )

        self.assertEqual(200, response.status_code)
        self.assertEqual(1, response.context['total_facturas'])
        self.assertEqual(
            [credit_service_invoice.pk],
            list(
                invoice.pk
                for invoice in response.context['pagina'].object_list
            ),
        )
        self.assertEqual(
            1,
            next(
                item['cantidad']
                for item in response.context['facturas_por_condicion']
                if item['label'] == 'Crédito'
            ),
        )
        self.assertEqual(
            1,
            next(
                item['cantidad']
                for item in response.context['facturas_por_tipo']
                if item['label'] == 'Servicios'
            ),
        )

    def test_creates_invoice_with_server_calculated_decimal_totals(self):
        creator = self.crear_usuario('billing-admin', rol='admin')
        self.client.force_login(creator)

        response = self.client.post(
            reverse('facturacion:crear'),
            self.datos_factura(monto_total='999999.99'),
        )

        self.assertEqual(302, response.status_code)
        invoice = Factura.objects.get()
        item = invoice.items.get()
        self.assertEqual('FAC-000001', invoice.numero_factura)
        self.assertEqual(creator.pk, invoice.creado_por_id)
        self.assertEqual(Decimal('0.05'), item.monto_total)
        self.assertEqual(Decimal('0.05'), invoice.subtotal)
        self.assertEqual(Decimal('0.00'), invoice.base_exenta)
        self.assertEqual(Decimal('0.05'), invoice.base_iva_16)
        self.assertEqual(Decimal('0.01'), invoice.monto_iva_16)
        self.assertEqual(Decimal('0.01'), invoice.total_iva)
        self.assertEqual(Decimal('0.06'), invoice.total_general)
        detail_response = self.client.get(
            reverse('facturacion:detalle', args=[invoice.pk]),
        )
        self.assertContains(detail_response, creator.username)
        self.assertContains(detail_response, '<details', html=False)
        self.assertContains(detail_response, '<summary', html=False)
        self.assertNotContains(detail_response, '<details open', html=False)
        self.assertContains(detail_response, 'Datos registrados')
        self.assertContains(detail_response, 'Razón social')
        self.assertContains(detail_response, 'Servicio de prueba')
        self.assertContains(detail_response, 'Precio unitario')
        self.assertNotContains(detail_response, "{'despues':")
        self.assertEqual(
            ['General (16%)'],
            [
                fila['etiqueta']
                for fila in detail_response.context['desglose_iva']['filas']
            ],
        )

        next_response = self.client.post(
            reverse('facturacion:crear'),
            self.datos_factura(fecha_emision='2027-01-02'),
        )
        self.assertEqual(302, next_response.status_code)
        next_invoice = Factura.objects.get(fecha_emision='2027-01-02')
        self.assertEqual('FAC-000002', next_invoice.numero_factura)

    def test_invoice_error_identifies_pending_advance_column_migration(self):
        self.client.force_login(
            self.crear_usuario('migration-error-admin', rol='admin'),
        )
        error = IntegrityError('not-null constraint violation')
        cause = Exception('database column constraint')
        cause.diag = SimpleNamespace(
            column_name='monto_anticipo',
            constraint_name=None,
        )
        error.__cause__ = cause

        with patch(
            'apps.facturacion.views.guardar_factura',
            side_effect=error,
        ):
            response = self.client.post(
                reverse('facturacion:crear'),
                self.datos_factura(),
            )

        self.assertEqual(200, response.status_code)
        self.assertContains(response, 'migración que elimina el campo')
        self.assertContains(response, 'Aplica las migraciones de Facturación')

    def test_invoice_calculates_and_persists_iva_by_rate(self):
        types = [
            TipoItemFactura.objects.create(
                categoria='servicios',
                nombre_servicio='Servicio gravado',
                tasa_iva=Decimal('16.00'),
            ),
            TipoItemFactura.objects.create(
                categoria='venta',
                nombre_servicio='Venta reducida',
                tasa_iva=Decimal('8.00'),
            ),
            TipoItemFactura.objects.create(
                categoria='arrendamiento',
                nombre_servicio='Arrendamiento exento',
                tasa_iva=Decimal('0.00'),
            ),
        ]
        self.client.force_login(
            self.crear_usuario('mixed-tax-admin', rol='admin'),
        )
        data = self.datos_factura(
            **{
                'items-TOTAL_FORMS': '3',
                'items-INITIAL_FORMS': '0',
                'items-0-tipo_item': str(types[0].pk),
                'items-0-descripcion': 'Servicio gravado',
                'items-0-cantidad': '1.00',
                'items-0-precio_unitario': '100.00',
                'items-1-tipo_item': str(types[1].pk),
                'items-1-descripcion': 'Venta reducida',
                'items-1-cantidad': '1.00',
                'items-1-precio_unitario': '100.00',
                'items-2-tipo_item': str(types[2].pk),
                'items-2-descripcion': 'Arrendamiento exento',
                'items-2-cantidad': '1.00',
                'items-2-precio_unitario': '100.00',
            },
        )

        response = self.client.post(reverse('facturacion:crear'), data)

        self.assertEqual(302, response.status_code)
        invoice = Factura.objects.get()
        details = {
            detail.descripcion: detail
            for detail in invoice.items.all()
        }
        self.assertEqual(set([
            'Servicio gravado',
            'Venta reducida',
            'Arrendamiento exento',
        ]), set(details))
        self.assertEqual(
            Decimal('0.00'),
            details['Servicio gravado'].monto_iva,
        )
        self.assertEqual(
            Decimal('0.00'),
            details['Venta reducida'].monto_iva,
        )
        self.assertEqual(
            Decimal('0.00'),
            details['Arrendamiento exento'].monto_iva,
        )
        self.assertEqual(Decimal('300.00'), invoice.subtotal)
        self.assertEqual(Decimal('24.00'), invoice.total_iva)
        self.assertEqual(Decimal('324.00'), invoice.total_general)
        self.assertEqual(Decimal('100.00'), invoice.base_exenta)
        self.assertEqual(Decimal('100.00'), invoice.base_iva_8)
        self.assertEqual(Decimal('8.00'), invoice.monto_iva_8)
        self.assertEqual(Decimal('100.00'), invoice.base_iva_16)
        self.assertEqual(Decimal('16.00'), invoice.monto_iva_16)
        self.assertEqual('por_alicuota', invoice.metodo_calculo_iva)
        self.assertEqual(
            {
                '0.00': {'base': '100.00', 'iva': '0.00'},
                '8.00': {'base': '100.00', 'iva': '8.00'},
                '16.00': {'base': '100.00', 'iva': '16.00'},
            },
            invoice.desglose_iva,
        )
        detail_response = self.client.get(
            reverse('facturacion:detalle', args=[invoice.pk]),
        )
        self.assertEqual(
            ['Exento (0%)', 'Reducida (8%)', 'General (16%)'],
            [
                fila['etiqueta']
                for fila in detail_response.context['desglose_iva']['filas']
            ],
        )

        types[0].tasa_iva = Decimal('8.00')
        types[0].save(update_fields=['tasa_iva'])
        details['Servicio gravado'].refresh_from_db()
        invoice.refresh_from_db()
        self.assertEqual(
            Decimal('16.00'),
            details['Servicio gravado'].tasa_iva,
        )
        self.assertEqual('por_alicuota', invoice.metodo_calculo_iva)
        self.assertEqual(Decimal('24.00'), invoice.total_iva)
        edit_response = self.client.get(
            reverse('facturacion:editar', args=[invoice.pk]),
        )
        self.assertContains(edit_response, 'data-tasa-iva="0.00"')

    def test_grouped_rounding_applies_once_to_each_rate_base(self):
        types = [
            TipoItemFactura.objects.create(
                categoria='servicios',
                nombre_servicio='Ítem general',
                tasa_iva=Decimal('16.00'),
            ),
            TipoItemFactura.objects.create(
                categoria='venta',
                nombre_servicio='Ítem reducido',
                tasa_iva=Decimal('8.00'),
            ),
            TipoItemFactura.objects.create(
                categoria='arrendamiento',
                nombre_servicio='Ítem exento',
                tasa_iva=Decimal('0.00'),
            ),
        ]
        line_types = [types[0], types[0], types[1], types[1], types[1], types[2]]
        data_overrides = {'items-TOTAL_FORMS': str(len(line_types))}
        for index, item_type in enumerate(line_types):
            data_overrides.update({
                f'items-{index}-tipo_item': str(item_type.pk),
                f'items-{index}-cantidad': '1.00',
                f'items-{index}-descripcion': f'Renglón {index + 1}',
                f'items-{index}-precio_unitario': '0.03',
            })
        self.client.force_login(
            self.crear_usuario('grouped-rounding-admin', rol='admin'),
        )

        response = self.client.post(
            reverse('facturacion:crear'),
            self.datos_factura(**data_overrides),
        )

        self.assertEqual(302, response.status_code)
        invoice = Factura.objects.get()
        self.assertEqual(Decimal('0.18'), invoice.subtotal)
        self.assertEqual(Decimal('0.06'), invoice.base_iva_16)
        self.assertEqual(Decimal('0.01'), invoice.monto_iva_16)
        self.assertEqual(Decimal('0.09'), invoice.base_iva_8)
        self.assertEqual(Decimal('0.01'), invoice.monto_iva_8)
        self.assertEqual(Decimal('0.03'), invoice.base_exenta)
        self.assertEqual(Decimal('0.02'), invoice.total_iva)
        self.assertEqual(Decimal('0.20'), invoice.total_general)
        self.assertEqual(
            Decimal('0.00'),
            sum(invoice.items.values_list('monto_iva', flat=True)),
        )
        self.client.force_login(
            self.crear_usuario('grouped-rounding-print-admin', rol='admin'),
        )
        detail_response = self.client.get(
            reverse('facturacion:detalle', args=[invoice.pk]),
        )
        self.assertEqual(
            ['Exento (0%)', 'Reducida (8%)', 'General (16%)'],
            [
                fila['etiqueta']
                for fila in detail_response.context['desglose_iva']['filas']
            ],
        )
        pdf_response = self.client.get(
            reverse('facturacion:imprimir', args=[invoice.pk]),
        )
        pdf_text = extraer_texto_pdf(pdf_response.content)
        self.assertIn(b'Monto exento', pdf_text)
        self.assertIn(b'IVA Reducida \\(8%\\)', pdf_text)
        self.assertIn(b'IVA General \\(16%\\)', pdf_text)
        self.assertIn(b'Total IVA', pdf_text)

    def test_grouping_supports_future_tax_rates(self):
        details = [
            SimpleNamespace(
                tasa_iva=Decimal('20.00'),
                monto_total=Decimal('10.00'),
                monto_iva=Decimal('0.00'),
            ),
            SimpleNamespace(
                tasa_iva=Decimal('20.00'),
                monto_total=Decimal('10.00'),
                monto_iva=Decimal('0.00'),
            ),
        ]

        breakdown = calcular_desglose_iva(details)

        self.assertEqual(
            {
                '20.00': {
                    'base': Decimal('20.00'),
                    'iva': Decimal('4.00'),
                },
            },
            breakdown,
        )
        self.assertEqual(
            'Adicional (20%)',
            etiqueta_alicuota_iva(Decimal('20.00')),
        )

    def test_item_type_catalog_can_be_registered_and_is_linked_from_invoice_list(self):
        self.client.force_login(
            self.crear_usuario('type-catalog-admin', rol='admin'),
        )

        response = self.client.post(
            reverse('facturacion:crear_tipo_item'),
            {
                'categoria': 'servicios',
                'nombre_servicio': 'Servicio de prueba',
                'tasa_iva': '8.00',
            },
        )

        self.assertRedirects(
            response,
            reverse('facturacion:tipos_items'),
        )
        tipo_item = TipoItemFactura.objects.get()
        self.assertEqual(Decimal('8.00'), tipo_item.tasa_iva)
        self.assertContains(
            self.client.get(reverse('facturacion:tipos_items')),
            'Servicio de prueba',
        )
        self.assertContains(
            self.client.get(reverse('facturacion:lista')),
            'Tipos de ítems',
        )

    def test_editing_invoice_deletes_selected_existing_item(self):
        item_type = TipoItemFactura.objects.create(
            categoria='servicios',
            nombre_servicio='Servicio para eliminar prueba',
            tasa_iva=Decimal('16.00'),
        )
        creator = self.crear_usuario('original-invoice-creator', rol='admin')
        invoice = Factura.objects.create(
            creado_por=creator,
            numero_factura='FAC-2026-000001',
            razon_social='Cliente',
            rif='J-12345678-9',
            domicilio_fiscal='Domicilio',
            telefono='555-0100',
            condiciones_pago='credito',
            subtotal=Decimal('30.00'),
            base_iva_16=Decimal('30.00'),
            monto_iva_16=Decimal('4.80'),
            desglose_iva={
                '16.00': {'base': '30.00', 'iva': '4.80'},
            },
            metodo_calculo_iva='por_renglon',
            total_iva=Decimal('4.80'),
            total_general=Decimal('34.80'),
        )
        item_to_delete = DetalleFactura.objects.create(
            factura=invoice,
            tipo_item=item_type,
            cantidad=Decimal('1.00'),
            descripcion='Ítem para eliminar',
            precio_unitario=Decimal('10.00'),
            monto_total=Decimal('10.00'),
            monto_iva=Decimal('1.60'),
        )
        remaining_item = DetalleFactura.objects.create(
            factura=invoice,
            tipo_item=item_type,
            cantidad=Decimal('2.00'),
            descripcion='Ítem que permanece',
            precio_unitario=Decimal('10.00'),
            monto_total=Decimal('20.00'),
            monto_iva=Decimal('3.20'),
        )
        self.client.force_login(self.crear_usuario('edit-admin', rol='admin'))

        response = self.client.post(
            reverse('facturacion:editar', args=[invoice.pk]),
            {
                'razon_social': 'Cliente',
                'tipo_identificacion': 'J',
                'rif': '12345678-9',
                'domicilio_fiscal': 'Domicilio',
                'telefono': '555-0100',
                'condiciones_pago': 'credito',
                'items-TOTAL_FORMS': '2',
                'items-INITIAL_FORMS': '2',
                'items-MIN_NUM_FORMS': '1',
                'items-MAX_NUM_FORMS': '1000',
                'items-0-id': str(item_to_delete.pk),
                'items-0-tipo_item': str(item_type.pk),
                'items-0-cantidad': '1.00',
                'items-0-descripcion': 'Ítem para eliminar',
                'items-0-precio_unitario': '10.00',
                'items-0-DELETE': 'on',
                'items-1-id': str(remaining_item.pk),
                'items-1-tipo_item': str(item_type.pk),
                'items-1-cantidad': '2.00',
                'items-1-descripcion': 'Ítem que permanece',
                'items-1-precio_unitario': '10.00',
            },
        )

        self.assertRedirects(
            response,
            reverse('facturacion:detalle', args=[invoice.pk]),
        )
        invoice.refresh_from_db()
        self.assertEqual(creator.pk, invoice.creado_por_id)
        self.assertFalse(
            DetalleFactura.objects.filter(pk=item_to_delete.pk).exists(),
        )
        self.assertEqual(
            ['Ítem que permanece'],
            list(invoice.items.values_list('descripcion', flat=True)),
        )
        self.assertEqual(Decimal('20.00'), invoice.subtotal)
        self.assertEqual(Decimal('3.20'), invoice.total_iva)
        self.assertEqual(Decimal('23.20'), invoice.total_general)
        self.assertEqual(Decimal('20.00'), invoice.base_iva_16)
        self.assertEqual('por_renglon', invoice.metodo_calculo_iva)
        detail_response = self.client.get(
            reverse('facturacion:detalle', args=[invoice.pk]),
        )
        self.assertContains(detail_response, 'Antes del cambio')
        self.assertContains(detail_response, 'Después del cambio')
        self.assertContains(detail_response, 'Ítem para eliminar')
        self.assertContains(detail_response, 'Ítem que permanece')
        self.assertNotContains(detail_response, "{'antes':")

    def test_receipt_data_is_copied_and_invoice_survives_receipt_deletion(self):
        receipt = self.crear_recibo()
        self.client.force_login(self.crear_usuario('receipt-admin', rol='admin'))

        prefill = self.client.get(
            reverse('facturacion:crear'),
            {'recibo': receipt.pk},
        )
        self.assertEqual(200, prefill.status_code)
        self.assertEqual(
            'Cliente de prueba',
            prefill.context['form'].initial['razon_social'],
        )
        self.assertEqual(
            'J',
            prefill.context['form'].initial['tipo_identificacion'],
        )
        self.assertEqual(
            'si',
            prefill.context['form'].initial['tiene_recibo'],
        )
        self.assertEqual(
            '12345678-9',
            prefill.context['form'].initial['rif'],
        )
        self.assertNotEqual(
            receipt.direccion_inmueble,
            prefill.context['form'].initial.get('domicilio_fiscal'),
        )

        response = self.client.post(
            reverse('facturacion:crear'),
            self.datos_factura(
                recibo_pago=str(receipt.pk),
                tiene_recibo='si',
            ),
        )
        self.assertEqual(302, response.status_code)
        invoice = Factura.objects.get()
        self.assertEqual(receipt.pk, invoice.recibo_pago_id)
        receipt.delete()
        invoice.refresh_from_db()
        self.assertIsNone(invoice.recibo_pago_id)
        self.assertEqual('Cliente de prueba', invoice.razon_social)
        self.assertEqual('J-12345678-9', invoice.rif)

    def test_receipt_association_defaults_to_no_and_can_be_disabled(self):
        receipt = self.crear_recibo()
        self.client.force_login(self.crear_usuario('manual-admin', rol='admin'))

        response = self.client.get(reverse('facturacion:crear'))
        self.assertEqual('no', response.context['form']['tiene_recibo'].value())
        self.assertEqual(
            'no',
            response.context['form']['usar_cliente'].value(),
        )
        self.assertContains(response, '¿Tiene recibo asociado?')
        self.assertContains(response, 'Seleccionar desde cliente')
        self.assertContains(
            response,
            f'href="{reverse("facturacion:clientes")}"',
        )
        self.assertContains(response, 'data-tiene-recibo="si"')
        self.assertContains(response, 'style="display:none"')
        html = response.content
        form_start = html.index(b'<form method="post" id="factura-form"')
        form_end = html.index(b'</form>', form_start)
        choice_button = html.index(b'data-tiene-recibo="si"')
        self.assertLess(form_start, choice_button)
        self.assertLess(choice_button, form_end)

        response = self.client.post(
            reverse('facturacion:crear'),
            self.datos_factura(
                recibo_pago=str(receipt.pk),
                tiene_recibo='no',
            ),
        )

        self.assertEqual(302, response.status_code)
        self.assertIsNone(Factura.objects.get().recibo_pago_id)

    def test_saves_cedula_with_v_prefix(self):
        self.client.force_login(self.crear_usuario('cedula-admin', rol='admin'))

        response = self.client.post(
            reverse('facturacion:crear'),
            self.datos_factura(
                tipo_identificacion='V',
                rif='12345678',
            ),
        )

        self.assertEqual(302, response.status_code)
        self.assertEqual('V-12345678', Factura.objects.get().rif)

    def test_registered_customer_prefills_manual_invoice_and_foreign_id(self):
        self.client.force_login(
            self.crear_usuario('customer-admin', rol='admin'),
        )
        response = self.client.post(
            reverse('facturacion:crear_cliente'),
            {
                'razon_social': 'Cliente extranjero',
                'tipo_identificacion': 'E',
                'rif': 'AB123CD',
                'domicilio_fiscal': 'Dirección registrada',
                'telefono': '555-0100',
                'documento_rif': SimpleUploadedFile(
                    'rif.pdf',
                    b'%PDF-1.4 documento de prueba',
                    content_type='application/pdf',
                ),
            },
        )
        self.assertRedirects(response, reverse('facturacion:clientes'))
        cliente = ClienteFactura.objects.get()
        self.assertEqual('E-AB123CD', cliente.rif)
        self.assertTrue(cliente.documento_rif.name.startswith('rif/'))
        self.addCleanup(
            cliente.documento_rif.storage.delete,
            cliente.documento_rif.name,
        )
        self.assertEqual(
            200,
            self.client.get(
                reverse('facturacion:descargar_rif', args=[cliente.pk]),
            ).status_code,
        )

        response = self.client.get(reverse('facturacion:lista'))
        self.assertContains(response, 'Seleccionar cliente')

        response = self.client.get(reverse('facturacion:clientes'))
        self.assertContains(response, f'?cliente={cliente.pk}')
        self.assertContains(
            response,
            f'href="{reverse("facturacion:lista")}"',
        )
        self.assertContains(response, 'Ir al dashboard de Facturación')

        response = self.client.get(
            reverse('facturacion:crear'),
            {'cliente': cliente.pk},
        )
        self.assertEqual(200, response.status_code)
        form = response.context['form']
        self.assertEqual('Cliente extranjero', form.initial['razon_social'])
        self.assertEqual('E', form.initial['tipo_identificacion'])
        self.assertEqual('AB123CD', form.initial['rif'])
        self.assertEqual('si', form.initial['usar_cliente'])
        self.assertEqual(cliente.pk, form.initial['cliente_existente'])
        self.assertEqual(
            'Dirección registrada',
            form.initial['domicilio_fiscal'],
        )
        self.assertContains(response, 'Seleccionar desde cliente')
        self.assertContains(
            response,
            f'href="{reverse("facturacion:clientes")}"',
        )
        self.assertContains(response, 'client-source-notice')

        response = self.client.post(
            reverse('facturacion:crear'),
            self.datos_factura(
                razon_social='Cliente extranjero',
                tipo_identificacion='E',
                rif='AB123CD',
                domicilio_fiscal='Dirección registrada',
                telefono='555-0100',
            ),
        )
        self.assertEqual(302, response.status_code)
        factura = Factura.objects.get()
        self.assertEqual('E-AB123CD', factura.rif)
        self.assertIsNone(factura.recibo_pago_id)

        cliente.razon_social = 'Nombre actualizado'
        cliente.save()
        factura.refresh_from_db()
        self.assertEqual('Cliente extranjero', factura.razon_social)

    def test_customer_registration_requires_a_valid_rif_document(self):
        self.client.force_login(
            self.crear_usuario('rif-required-admin', rol='admin'),
        )
        response = self.client.post(
            reverse('facturacion:crear_cliente'),
            {
                'razon_social': 'Cliente sin RIF',
                'tipo_identificacion': 'J',
                'rif': '12345678-9',
                'domicilio_fiscal': 'Dirección',
                'telefono': '555-0100',
            },
        )
        self.assertEqual(200, response.status_code)
        self.assertIn('documento_rif', response.context['form'].errors)
        self.assertFalse(ClienteFactura.objects.exists())

    def test_payment_condition_is_recorded_without_an_advance_amount(self):
        self.client.force_login(
            self.crear_usuario('prepaid-admin', rol='admin'),
        )
        form_response = self.client.get(reverse('facturacion:crear'))
        self.assertNotContains(form_response, 'Anticipo abonado')
        self.assertNotContains(form_response, 'Saldo pendiente')

        response = self.client.post(
            reverse('facturacion:crear'),
            self.datos_factura(
                fecha_emision='2026-11-29',
                condiciones_pago='anticipo',
                monto_anticipo='999.99',
            ),
        )
        self.assertEqual(302, response.status_code)
        factura = Factura.objects.get()
        self.assertEqual(
            'Pago Anticipado',
            factura.get_condiciones_pago_display(),
        )
        self.assertEqual('creada', factura.historial.get().accion)

        list_response = self.client.get(reverse('facturacion:lista'))
        self.assertContains(list_response, 'Pago Anticipado')

        detail = self.client.get(
            reverse('facturacion:detalle', args=[factura.pk]),
        )
        self.assertContains(detail, 'Pago Anticipado')
        self.assertNotContains(detail, 'Anticipo abonado')
        self.assertNotContains(detail, 'Saldo pendiente')

        print_response = self.client.get(
            reverse('facturacion:imprimir', args=[factura.pk]),
        )
        self.assertEqual(200, print_response.status_code)
        print_text = extraer_texto_pdf(print_response.content)
        self.assertIn(b'Pago Anticipado', print_text)
        self.assertNotIn(b'Anticipo (Bs.)', print_text)
        self.assertNotIn(b'Saldo pendiente', print_text)

    def test_new_invoice_date_cannot_precede_highest_number_even_if_annulled(self):
        Factura.objects.create(
            numero_factura='FAC-000004',
            fecha_emision='2026-11-29',
            razon_social='Factura histórica',
            rif='J-12345678-9',
            domicilio_fiscal='Domicilio',
            telefono='555-0100',
            condiciones_pago='credito',
            anulada=True,
        )
        self.client.force_login(
            self.crear_usuario('chronology-admin', rol='admin'),
        )

        response = self.client.post(
            reverse('facturacion:crear'),
            self.datos_factura(fecha_emision='2026-11-28'),
        )

        self.assertEqual(200, response.status_code)
        self.assertIn('fecha_emision', response.context['form'].errors)
        self.assertEqual(1, Factura.objects.count())

    def test_invoice_cancellation_requires_reason_and_keeps_number(self):
        creator = self.crear_usuario('cancellation-admin', rol='admin')
        factura = Factura.objects.create(
            numero_factura='FAC-000001',
            fecha_emision='2026-11-29',
            razon_social='Factura para anular',
            rif='J-12345678-9',
            domicilio_fiscal='Domicilio',
            telefono='555-0100',
            condiciones_pago='credito',
        )
        self.client.force_login(creator)

        invalid_response = self.client.post(
            reverse('facturacion:anular', args=[factura.pk]),
            {'motivo': 'no'},
        )
        self.assertRedirects(
            invalid_response,
            reverse('facturacion:detalle', args=[factura.pk]),
        )
        factura.refresh_from_db()
        self.assertFalse(factura.anulada)

        response = self.client.post(
            reverse('facturacion:anular', args=[factura.pk]),
            {'motivo': 'Factura duplicada'},
        )
        self.assertRedirects(
            response,
            reverse('facturacion:detalle', args=[factura.pk]),
        )
        factura.refresh_from_db()
        self.assertTrue(factura.anulada)
        self.assertEqual(creator.pk, factura.anulada_por_id)
        self.assertEqual('Factura duplicada', factura.motivo_anulacion)
        self.assertEqual('FAC-000001', factura.numero_factura)
        self.assertEqual('anulada', factura.historial.get().accion)
        detail_response = self.client.get(
            reverse('facturacion:detalle', args=[factura.pk]),
        )
        self.assertContains(detail_response, 'Factura anulada')
        self.assertContains(detail_response, 'Sí')
        self.assertContains(detail_response, 'No')
        default_list = self.client.get(reverse('facturacion:lista'))
        self.assertEqual(0, default_list.context['total_facturas'])
        annulled_list = self.client.get(
            reverse('facturacion:lista'),
            {'estado_factura': 'anuladas'},
        )
        self.assertEqual(1, annulled_list.context['total_facturas'])

    def test_selecting_existing_customer_requires_a_customer(self):
        form = FacturaForm(data=self.datos_factura(
            usar_cliente='si',
            cliente_existente='',
        ))

        self.assertFalse(form.is_valid())
        self.assertIn('cliente_existente', form.errors)

    def test_customer_search_combines_filters_and_preserves_them_across_pages(self):
        for index in range(12):
            ClienteFactura.objects.create(
                razon_social=f'Empresa registrada {index + 1}',
                rif=f'E-CLI{index:04d}',
                telefono=f'555-12{index:02d}',
                domicilio_fiscal=f'Av Central, local {index + 1}',
            )
        self.client.force_login(
            self.crear_usuario('customer-search-admin', rol='admin'),
        )

        response = self.client.get(
            reverse('facturacion:clientes'),
            {
                'q': 'Central',
                'razon_social': 'Empresa registrada',
                'telefono': '555-12',
                'domicilio_fiscal': 'Av Central',
                'page': '2',
            },
        )

        self.assertEqual(200, response.status_code)
        self.assertEqual(12, response.context['pagina'].paginator.count)
        self.assertEqual(2, len(response.context['pagina'].object_list))
        self.assertContains(response, 'razon_social=Empresa+registrada')
        self.assertContains(response, 'telefono=555-12')
        self.assertContains(response, 'domicilio_fiscal=Av+Central')
        self.assertContains(response, 'q=Central')

        response = self.client.get(
            reverse('facturacion:clientes'),
            {'rif': 'E-CLI0001'},
        )
        self.assertEqual(1, response.context['pagina'].paginator.count)
        self.assertContains(response, 'E-CLI0001')

    def test_payment_condition_is_a_dropdown_with_only_supported_new_values(self):
        form = FacturaForm()

        self.assertNotIn('monto_anticipo', form.fields)
        self.assertEqual(
            list(CONDICIONES_PAGO_CHOICES),
            list(form.fields['condiciones_pago'].choices)[1:],
        )
        self.assertEqual(
            [
                ('credito', 'Crédito'),
                ('anticipo', 'Pago Anticipado'),
                ('de_contado', 'De contado'),
            ],
            CONDICIONES_PAGO_CHOICES,
        )
        self.assertIsInstance(
            form.fields['condiciones_pago'].widget,
            forms.Select,
        )

        valid_form = FacturaForm(data=self.datos_factura(
            condiciones_pago='de_contado',
        ))
        self.assertTrue(valid_form.is_valid(), valid_form.errors)
        invalid_form = FacturaForm(data=self.datos_factura(
            condiciones_pago='pago inventado',
        ))
        self.assertFalse(invalid_form.is_valid())
        self.assertIn('condiciones_pago', invalid_form.errors)

        for value, label in CONDICIONES_PAGO_CHOICES:
            payment_form = FacturaForm(data=self.datos_factura(
                condiciones_pago=value,
            ))
            self.assertTrue(payment_form.is_valid(), payment_form.errors)
            self.assertEqual(
                label,
                payment_form.instance.get_condiciones_pago_display(),
            )

    def test_invoice_requires_phone_and_payment_condition(self):
        form = FacturaForm(data=self.datos_factura(
            telefono='',
            condiciones_pago='',
        ))

        self.assertFalse(form.is_valid())
        self.assertIn('telefono', form.errors)
        self.assertIn('condiciones_pago', form.errors)

    def test_every_invoice_detail_field_is_required(self):
        form = DetalleFacturaForm(data={
            'tipo_item': '',
            'cantidad': '',
            'descripcion': '',
            'precio_unitario': '',
        })

        self.assertFalse(form.is_valid())
        for field in ('tipo_item', 'cantidad', 'descripcion', 'precio_unitario'):
            self.assertIn(field, form.errors)

    def test_a_receipt_can_only_be_used_by_one_invoice(self):
        receipt = self.crear_recibo()
        first = Factura.objects.create(
            recibo_pago=receipt,
            numero_factura='FAC-2026-000001',
            razon_social='Cliente',
            rif='J-12345678-9',
            domicilio_fiscal='Domicilio',
            telefono='555-0100',
            condiciones_pago='credito',
        )
        first.full_clean()

        second = Factura(
            recibo_pago=receipt,
            numero_factura='FAC-2026-000002',
            razon_social='Cliente',
            rif='J-12345678-9',
            domicilio_fiscal='Domicilio',
            telefono='555-0100',
            condiciones_pago='credito',
        )
        with self.assertRaises(ValidationError):
            second.full_clean()

    def test_receipt_prefill_and_identification_format_validation(self):
        receipt = self.crear_recibo(rif_cedula_identidad='V12345678')
        form = FacturaForm(
            receipt_prefill=receipt,
        )
        self.assertEqual('V', form.initial['tipo_identificacion'])
        self.assertEqual('12345678', form.initial['rif'])
        self.assertFalse(form.is_bound)

        invalid_rif_form = FacturaForm(data={
            'fecha_emision': '2026-11-29',
            'razon_social': 'Cliente',
            'tipo_identificacion': 'J',
            'rif': '12345678',
            'domicilio_fiscal': 'Domicilio',
            'telefono': '555-0100',
            'condiciones_pago': 'credito',
            'recibo_pago': '',
        })
        self.assertFalse(invalid_rif_form.is_valid())
        self.assertIn('rif', invalid_rif_form.errors)

        valid_cedula_form = FacturaForm(data={
            'fecha_emision': '2026-11-29',
            'razon_social': 'Cliente',
            'tipo_identificacion': 'V',
            'rif': '12345678',
            'tiene_recibo': 'no',
            'usar_cliente': 'no',
            'cliente_existente': '',
            'domicilio_fiscal': 'Domicilio',
            'telefono': '555-0100',
            'condiciones_pago': 'credito',
            'recibo_pago': '',
        })
        self.assertTrue(valid_cedula_form.is_valid())
        self.assertEqual('V-12345678', valid_cedula_form.cleaned_data['rif'])

        rif_receipt = self.crear_recibo(
            numero_recibo=20003,
            rif_cedula_identidad='J123456789',
        )
        rif_form = FacturaForm(receipt_prefill=rif_receipt)
        self.assertEqual('J', rif_form.initial['tipo_identificacion'])
        self.assertEqual('12345678-9', rif_form.initial['rif'])

        long_description = DetalleFacturaForm(data={
            'cantidad': '1',
            'descripcion': 'x' * (MAX_DESCRIPTION_LENGTH + 1),
            'precio_unitario': '1.00',
        })
        self.assertFalse(long_description.is_valid())
        self.assertIn('descripcion', long_description.errors)

    def test_receipt_selector_hides_cancelled_or_already_invoiced_receipts(self):
        eligible = self.crear_recibo(numero_recibo=20000)
        invoiced = self.crear_recibo(
            numero_recibo=20001,
            rif_cedula_identidad='J-87654321-0',
        )
        cancelled = self.crear_recibo(
            numero_recibo=20002,
            rif_cedula_identidad='V-12345678-9',
            anulado=True,
        )
        Factura.objects.create(
            recibo_pago=invoiced,
            numero_factura='FAC-2026-000001',
            razon_social='Cliente',
            rif='J-12345678-9',
            domicilio_fiscal='Domicilio',
        )
        self.client.force_login(self.crear_usuario('select-admin', rol='admin'))

        response = self.client.get(reverse('facturacion:seleccionar_recibo'))

        self.assertContains(response, str(eligible.numero_recibo))
        self.assertNotContains(response, str(invoiced.numero_recibo))
        self.assertNotContains(response, str(cancelled.numero_recibo))

    def test_print_view_returns_clean_invoice_pdf(self):
        invoice = Factura.objects.create(
            numero_factura='FAC-2026-000001',
            razon_social='Cliente',
            rif='J-12345678-9',
            domicilio_fiscal='Domicilio',
            telefono='555-0100',
            condiciones_pago='credito',
            subtotal=Decimal('1234567.89'),
            total_iva=Decimal('197530.86'),
            total_general=Decimal('1432098.75'),
            base_iva_16=Decimal('1234567.89'),
            monto_iva_16=Decimal('197530.86'),
            desglose_iva={
                '16.00': {
                    'base': '1234567.89',
                    'iva': '197530.86',
                },
            },
        )
        DetalleFactura.objects.create(
            factura=invoice,
            cantidad=Decimal('1.00'),
            descripcion='Servicio',
            precio_unitario=Decimal('1234567.89'),
            monto_total=Decimal('1234567.89'),
            tasa_iva=Decimal('16.00'),
            monto_iva=Decimal('197530.86'),
        )
        self.client.force_login(self.crear_usuario('print-admin', rol='admin'))

        response = self.client.get(
            reverse('facturacion:imprimir', args=[invoice.pk]),
        )

        self.assertEqual(200, response.status_code)
        self.assertEqual('application/pdf', response['Content-Type'])
        self.assertTrue(response.content.startswith(b'%PDF'))
        self.assertIn(b'/MediaBox [ 0 0 612 792 ]', response.content)
        pdf_text = extraer_texto_pdf(response.content)
        self.assertIn(b'FAC-2026-000001', pdf_text)
        self.assertIn(b'Cliente', pdf_text)
        self.assertIn(
            invoice.fecha_emision.strftime('%d/%m/%Y').encode(),
            pdf_text,
        )
        self.assertIn(b'1.234.567,89', pdf_text)
        self.assertEqual(1, pdf_text.count(b'197.530,86'))
        self.assertIn(b'cuota IVA', pdf_text)
        self.assertIn(b'IVA General \\(16%\\)', pdf_text)
        self.assertIn(b'General \\(16%\\)', pdf_text)
        self.assertNotIn(b'127.0.0.1', pdf_text)
        self.assertNotIn(b'http', pdf_text)
        self.assertNotIn(b'Generado:', pdf_text)

    def test_print_view_refuses_legacy_invoice_with_more_than_fifteen_items(self):
        invoice = Factura.objects.create(
            numero_factura='FAC-LEGACY-OVER-LIMIT',
            razon_social='Cliente',
            rif='J-12345678-9',
            domicilio_fiscal='Domicilio',
            telefono='555-0100',
            condiciones_pago='credito',
        )
        for index in range(MAX_ITEMS_PER_FACTURA + 1):
            DetalleFactura.objects.create(
                factura=invoice,
                cantidad=Decimal('1.00'),
                descripcion=f'Ítem {index + 1}',
                precio_unitario=Decimal('10.00'),
            )
        self.client.force_login(self.crear_usuario('print-limit-admin', rol='admin'))

        response = self.client.get(
            reverse('facturacion:imprimir', args=[invoice.pk]),
            follow=True,
        )

        self.assertEqual(200, response.status_code)
        self.assertContains(response, 'supera el límite de 15 ítems')

    def test_detail_formset_rejects_more_than_fifteen_items(self):
        formset = DetalleFacturaFormSet(
            data={
                'items-TOTAL_FORMS': str(MAX_ITEMS_PER_FACTURA + 1),
                'items-INITIAL_FORMS': '0',
                'items-MIN_NUM_FORMS': '1',
                'items-MAX_NUM_FORMS': '1000',
            },
            instance=Factura(),
            prefix='items',
        )

        self.assertFalse(formset.is_valid())
        self.assertIn(
            str(MAX_ITEMS_PER_FACTURA),
            str(formset.non_form_errors()),
        )

    def test_detail_formset_requires_at_least_one_item(self):
        formset = DetalleFacturaFormSet(
            data={
                'items-TOTAL_FORMS': '1',
                'items-INITIAL_FORMS': '0',
                'items-MIN_NUM_FORMS': '1',
                'items-MAX_NUM_FORMS': '1000',
                'items-0-cantidad': '',
                'items-0-descripcion': '',
                'items-0-precio_unitario': '',
            },
            instance=Factura(),
            prefix='items',
        )

        self.assertFalse(formset.is_valid())


class FacturaSequenceMigrationTests(TransactionTestCase):
    migrate_from = ('facturacion', '0006_factura_creado_por')
    migrate_to = ('facturacion', '0007_factura_global_sequence')

    def setUp(self):
        super().setUp()
        executor = MigrationExecutor(connection)
        executor.migrate([self.migrate_from])
        old_apps = executor.loader.project_state(
            [self.migrate_from],
        ).apps
        SecuenciaFactura = old_apps.get_model(
            'facturacion',
            'SecuenciaFactura',
        )
        SecuenciaFactura.objects.create(anio=2025, ultimo_numero=9)
        SecuenciaFactura.objects.create(anio=2026, ultimo_numero=4)

        executor = MigrationExecutor(connection)
        executor.migrate([self.migrate_to])

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_global_counter_continues_after_previous_year_sequences(self):
        self.assertEqual('FAC-000014', generar_numero_factura())
        self.assertEqual(
            {('2025', 9), ('2026', 4), ('global', 14)},
            set(SecuenciaFactura.objects.values_list(
                'serie',
                'ultimo_numero',
            )),
        )


class FacturaVatBreakdownMigrationTests(TransactionTestCase):
    migrate_from = (
        'facturacion',
        '0009_remove_factura_monto_anticipo_and_more',
    )
    migrate_to = ('facturacion', '0010_invoice_vat_breakdown')

    def setUp(self):
        super().setUp()
        executor = MigrationExecutor(connection)
        executor.migrate([self.migrate_from])
        old_apps = executor.loader.project_state(
            [self.migrate_from],
        ).apps
        OldFactura = old_apps.get_model('facturacion', 'Factura')
        OldDetalleFactura = old_apps.get_model(
            'facturacion',
            'DetalleFactura',
        )
        factura = OldFactura.objects.create(
            numero_factura='FAC-HISTORICA-REDONDEO',
            fecha_emision='2026-01-01',
            razon_social='Cliente histórico',
            rif='J-12345678-9',
            domicilio_fiscal='Domicilio',
            telefono='555-0100',
            condiciones_pago='credito',
            subtotal=Decimal('0.06'),
            iva=Decimal('0.00'),
            total=Decimal('0.06'),
        )
        for descripcion in ('Renglón A', 'Renglón B'):
            OldDetalleFactura.objects.create(
                factura=factura,
                cantidad=Decimal('1.00'),
                descripcion=descripcion,
                precio_unitario=Decimal('0.03'),
                tasa_iva=Decimal('16.00'),
                monto_total=Decimal('0.03'),
                monto_iva=Decimal('0.00'),
            )

        executor = MigrationExecutor(connection)
        executor.migrate([self.migrate_to])

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_migration_preserves_historical_totals_and_adds_rate_breakdown(self):
        apps = MigrationExecutor(connection).loader.project_state(
            [self.migrate_to],
        ).apps
        FacturaMigrada = apps.get_model('facturacion', 'Factura')
        factura = FacturaMigrada.objects.get(
            numero_factura='FAC-HISTORICA-REDONDEO',
        )

        self.assertEqual(Decimal('0.00'), factura.total_iva)
        self.assertEqual(Decimal('0.06'), factura.total_general)
        self.assertEqual(Decimal('0.06'), factura.base_iva_16)
        self.assertEqual(Decimal('0.00'), factura.monto_iva_16)
        self.assertEqual('por_renglon', factura.metodo_calculo_iva)
        self.assertEqual(
            {
                '16.00': {'base': '0.06', 'iva': '0.00'},
            },
            factura.desglose_iva,
        )
