from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from apps.recibos.models import Recibo

from .forms import DetalleFacturaForm, DetalleFacturaFormSet, FacturaForm
from .models import DetalleFactura, Factura, MAX_DESCRIPTION_LENGTH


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
        data = {
            'fecha_emision': '2026-11-29',
            'razon_social': 'Cliente de prueba',
            'tipo_identificacion': 'J',
            'rif': '12345678-9',
            'tiene_recibo': 'no',
            'domicilio_fiscal': 'Domicilio fiscal de prueba',
            'telefono': '',
            'condiciones_pago': '',
            'recibo_pago': '',
            'items-TOTAL_FORMS': '1',
            'items-INITIAL_FORMS': '0',
            'items-MIN_NUM_FORMS': '1',
            'items-MAX_NUM_FORMS': '1000',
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

        self.client.force_login(self.crear_usuario('admin-user', rol='admin'))
        self.assertEqual(
            200,
            self.client.get(reverse('facturacion:lista')).status_code,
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

    def test_creates_invoice_with_server_calculated_decimal_totals(self):
        self.client.force_login(self.crear_usuario('billing-admin', rol='admin'))

        response = self.client.post(
            reverse('facturacion:crear'),
            self.datos_factura(monto_total='999999.99'),
        )

        self.assertEqual(302, response.status_code)
        invoice = Factura.objects.get()
        item = invoice.items.get()
        self.assertEqual('FAC-2026-000001', invoice.numero_factura)
        self.assertEqual(Decimal('0.05'), item.monto_total)
        self.assertEqual(Decimal('0.05'), invoice.subtotal)
        self.assertEqual(Decimal('0.01'), invoice.iva)
        self.assertEqual(Decimal('0.06'), invoice.total)

    def test_editing_invoice_deletes_selected_existing_item(self):
        invoice = Factura.objects.create(
            numero_factura='FAC-2026-000001',
            razon_social='Cliente',
            rif='J-12345678-9',
            domicilio_fiscal='Domicilio',
            subtotal=Decimal('30.00'),
            iva=Decimal('4.80'),
            total=Decimal('34.80'),
        )
        item_to_delete = DetalleFactura.objects.create(
            factura=invoice,
            cantidad=Decimal('1.00'),
            descripcion='Ítem para eliminar',
            precio_unitario=Decimal('10.00'),
            monto_total=Decimal('10.00'),
        )
        remaining_item = DetalleFactura.objects.create(
            factura=invoice,
            cantidad=Decimal('2.00'),
            descripcion='Ítem que permanece',
            precio_unitario=Decimal('10.00'),
            monto_total=Decimal('20.00'),
        )
        self.client.force_login(self.crear_usuario('edit-admin', rol='admin'))

        response = self.client.post(
            reverse('facturacion:editar', args=[invoice.pk]),
            {
                'razon_social': 'Cliente',
                'tipo_identificacion': 'J',
                'rif': '12345678-9',
                'domicilio_fiscal': 'Domicilio',
                'telefono': '',
                'condiciones_pago': '',
                'items-TOTAL_FORMS': '2',
                'items-INITIAL_FORMS': '2',
                'items-MIN_NUM_FORMS': '1',
                'items-MAX_NUM_FORMS': '1000',
                'items-0-id': str(item_to_delete.pk),
                'items-0-cantidad': '1.00',
                'items-0-descripcion': 'Ítem para eliminar',
                'items-0-precio_unitario': '10.00',
                'items-0-DELETE': 'on',
                'items-1-id': str(remaining_item.pk),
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
        self.assertFalse(
            DetalleFactura.objects.filter(pk=item_to_delete.pk).exists(),
        )
        self.assertEqual(
            ['Ítem que permanece'],
            list(invoice.items.values_list('descripcion', flat=True)),
        )
        self.assertEqual(Decimal('20.00'), invoice.subtotal)
        self.assertEqual(Decimal('3.20'), invoice.iva)
        self.assertEqual(Decimal('23.20'), invoice.total)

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
        self.assertContains(response, '¿Tiene recibo asociado?')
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

    def test_a_receipt_can_only_be_used_by_one_invoice(self):
        receipt = self.crear_recibo()
        first = Factura.objects.create(
            recibo_pago=receipt,
            numero_factura='FAC-2026-000001',
            razon_social='Cliente',
            rif='J-12345678-9',
            domicilio_fiscal='Domicilio',
        )
        first.full_clean()

        second = Factura(
            recibo_pago=receipt,
            numero_factura='FAC-2026-000002',
            razon_social='Cliente',
            rif='J-12345678-9',
            domicilio_fiscal='Domicilio',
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
            'domicilio_fiscal': 'Domicilio',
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

    def test_print_view_uses_decimal_venezuelan_format_and_ten_minimum_rows(self):
        invoice = Factura.objects.create(
            numero_factura='FAC-2026-000001',
            razon_social='Cliente',
            rif='J-12345678-9',
            domicilio_fiscal='Domicilio',
            subtotal=Decimal('1234567.89'),
            iva=Decimal('197530.86'),
            total=Decimal('1432098.75'),
        )
        DetalleFactura.objects.create(
            factura=invoice,
            cantidad=Decimal('1.00'),
            descripcion='Servicio',
            precio_unitario=Decimal('1234567.89'),
            monto_total=Decimal('1234567.89'),
        )
        self.client.force_login(self.crear_usuario('print-admin', rol='admin'))

        response = self.client.get(
            reverse('facturacion:imprimir', args=[invoice.pk]),
        )

        self.assertEqual(200, response.status_code)
        self.assertContains(response, '1.234.567,89')
        self.assertEqual(9, len(response.context['filas_vacias']))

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
