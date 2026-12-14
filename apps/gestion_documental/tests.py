from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from apps.territorio.models import Comuna, Estado, Municipio, Parroquia

from .forms import (
    ExpedienteForm,
    MultiplePDFField,
    OficinaRegistroPublicoForm,
    TitularForm,
)
from .models import (
    EstatusDocumento,
    Expediente,
    OficinaRegistroPublico,
    Titular,
    TipoDocumento,
)


class GestionDocumentalTests(TestCase):
    def setUp(self):
        self.estado = Estado.objects.create(nombre='Estado de prueba')
        self.otro_estado = Estado.objects.create(nombre='Otro estado')
        self.municipio = Municipio.objects.create(
            nombre='Municipio de prueba',
            estado=self.estado,
        )
        self.otro_municipio = Municipio.objects.create(
            nombre='Municipio ajeno',
            estado=self.otro_estado,
        )
        self.parroquia = Parroquia.objects.create(
            nombre='Parroquia de prueba',
            municipio=self.municipio,
        )
        self.comuna = Comuna.objects.create(
            nombre='Comuna de prueba',
            parroquia=self.parroquia,
        )
        self.titular = Titular.objects.create(nombre='Titular de prueba')
        self.tipo_documento, _ = TipoDocumento.objects.get_or_create(
            nombre='Documento de propiedad',
        )
        self.estatus = EstatusDocumento.objects.create(nombre='Estatus de prueba')

    def crear_usuario_con_permisos_catalogos(self, username, rol):
        user = get_user_model().objects.create_user(
            username=username,
            password='test-password',
            rol=rol,
        )
        permissions = Permission.objects.filter(
            content_type__app_label='users',
            codename__in=[
                'ver_gestor_documental',
                'gestionar_catalogos_documentales',
            ],
        )
        user.user_permissions.add(*permissions)
        return user

    def crear_expediente(self, **overrides):
        values = {
            'estado': self.estado,
            'municipio': self.municipio,
            'parroquia': self.parroquia,
            'comuna': self.comuna,
            'tipo_documento': self.tipo_documento,
            'titular': self.titular,
            'numero_protocolo': 'PROTO-1',
            'numero_tomo': 'TOMO-1',
            'superficie_m2': Decimal('12500.00'),
            'direccion': 'Dirección de prueba',
            'lindero_norte': 'Norte',
            'lindero_sur': 'Sur',
            'lindero_este': 'Este',
            'lindero_oeste': 'Oeste',
            'estatus': self.estatus,
        }
        values.update(overrides)
        return Expediente(**values)

    def test_code_sequence_is_continuous_and_hectares_are_calculated(self):
        first = self.crear_expediente()
        first.save()
        second = self.crear_expediente()
        second.save()

        self.assertRegex(first.codigo, r'^EXP-\d{4}-000001$')
        self.assertRegex(second.codigo, r'^EXP-\d{4}-000002$')
        self.assertEqual(Decimal('1.2500'), first.superficie_hectareas)

    def test_rejects_municipality_from_another_state(self):
        expediente = self.crear_expediente(municipio=self.otro_municipio)

        with self.assertRaises(ValidationError) as error:
            expediente.full_clean()

        self.assertIn('municipio', error.exception.message_dict)

    def test_rejects_office_from_a_different_parish(self):
        other_parish = Parroquia.objects.create(
            nombre='Parroquia ajena',
            municipio=self.otro_municipio,
        )
        office = OficinaRegistroPublico.objects.create(
            nombre='Registro ajeno',
            parroquia=other_parish,
        )
        expediente = self.crear_expediente(oficina_registro_publico=office)

        with self.assertRaises(ValidationError) as error:
            expediente.full_clean()

        self.assertIn('oficina_registro_publico', error.exception.message_dict)

    def test_utm_coordinates_are_required_only_above_one_thousand_square_metres(self):
        expediente = self.crear_expediente(
            superficie_m2=Decimal('1000.00'),
            estatus=None,
        )
        expediente.clean()

        expediente.superficie_m2 = Decimal('1000.01')
        with self.assertRaises(ValidationError) as error:
            expediente.clean()
        self.assertTrue(
            {'utm_zona', 'utm_este', 'utm_norte'}.issubset(
                error.exception.message_dict,
            ),
        )

        expediente.utm_zona = 19
        expediente.utm_este = Decimal('500000.00')
        expediente.utm_norte = Decimal('1000000.00')
        expediente.clean()

        expediente.utm_norte = None
        with self.assertRaises(ValidationError) as error:
            expediente.clean()
        self.assertIn('utm_norte', error.exception.message_dict)

    def test_editing_legacy_expediente_only_requires_utm_if_area_changes(self):
        expediente = self.crear_expediente()
        expediente.save()
        form_data = {
            'estado': self.estado.pk,
            'municipio': self.municipio.pk,
            'parroquia': self.parroquia.pk,
            'comuna': self.comuna.pk,
            'tipo_documento': self.tipo_documento.pk,
            'titular': self.titular.pk,
            'oficina_registro_publico': '',
            'nombre_libro': '',
            'numero_tomo': 'TOMO-1',
            'numero_folio': '',
            'numero_protocolo': 'PROTO-1',
            'fecha_registro': expediente.fecha_registro.isoformat(),
            'superficie_m2': '12500.00',
            'utm_zona': '',
            'utm_este': '',
            'utm_norte': '',
            'direccion': 'Dirección de prueba',
            'lindero_norte': 'Norte',
            'lindero_sur': 'Sur',
            'lindero_este': 'Este',
            'lindero_oeste': 'Oeste',
            'observaciones': '',
        }

        unchanged_form = ExpedienteForm(data=form_data, instance=expediente)
        self.assertTrue(unchanged_form.is_valid(), unchanged_form.errors)

        form_data['superficie_m2'] = '13000.00'
        changed_form = ExpedienteForm(data=form_data, instance=expediente)
        self.assertFalse(changed_form.is_valid())
        self.assertIn('utm_zona', changed_form.errors)

    def test_new_expediente_requires_office_filtered_to_selected_parish(self):
        office = OficinaRegistroPublico.objects.create(
            nombre='Registro local',
            parroquia=self.parroquia,
        )
        other_parish = Parroquia.objects.create(
            nombre='Parroquia ajena',
            municipio=self.otro_municipio,
        )
        OficinaRegistroPublico.objects.create(
            nombre='Registro ajeno',
            parroquia=other_parish,
        )

        form = ExpedienteForm(data={'parroquia': str(self.parroquia.pk)})

        self.assertTrue(form.fields['oficina_registro_publico'].required)
        self.assertFalse(form.is_valid())
        self.assertIn('oficina_registro_publico', form.errors)
        self.assertEqual(
            [office.pk],
            list(
                form.fields['oficina_registro_publico'].queryset.values_list(
                    'pk',
                    flat=True,
                ),
            ),
        )

        legacy_expediente = self.crear_expediente(tipo_documento=None)
        legacy_expediente.save()
        legacy_form = ExpedienteForm(instance=legacy_expediente)
        self.assertFalse(
            legacy_form.fields['oficina_registro_publico'].required,
        )

    def test_title_fields_are_required_for_new_and_optional_for_legacy_expedientes(self):
        form = ExpedienteForm()
        title_fields = [
            'tipo_documento',
            'titular',
            'nombre_libro',
            'numero_tomo',
            'numero_folio',
            'numero_protocolo',
        ]
        self.assertEqual(
            title_fields,
            [
                field_name
                for field_name in form.fields
                if field_name in title_fields
            ],
        )
        for field_name in ('tipo_documento', 'nombre_libro', 'numero_folio'):
            self.assertTrue(form.fields[field_name].required)

        legacy_expediente = self.crear_expediente(tipo_documento=None)
        legacy_expediente.save()
        legacy_form = ExpedienteForm(instance=legacy_expediente)
        for field_name in ('tipo_documento', 'nombre_libro', 'numero_folio'):
            self.assertFalse(legacy_form.fields[field_name].required)
        self.assertNotIn('estatus', form.fields)

    def test_office_catalog_form_follows_state_municipality_parish_hierarchy(self):
        form = OficinaRegistroPublicoForm(data={
            'estado': str(self.estado.pk),
            'municipio': str(self.municipio.pk),
            'parroquia': str(self.parroquia.pk),
            'nombre': 'Registro del municipio',
            'activo': 'on',
        })

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(
            ['estado', 'municipio', 'parroquia', 'nombre', 'activo'],
            list(form.fields),
        )
        office = form.save()
        self.assertEqual(self.parroquia, office.parroquia)

        invalid_form = OficinaRegistroPublicoForm(data={
            'estado': str(self.estado.pk),
            'municipio': str(self.otro_municipio.pk),
            'parroquia': str(self.parroquia.pk),
            'nombre': 'Registro con ubicación inconsistente',
            'activo': 'on',
        })
        self.assertFalse(invalid_form.is_valid())

        invalid_state_form = OficinaRegistroPublicoForm(data={
            'estado': str(self.otro_estado.pk),
            'municipio': str(self.municipio.pk),
            'parroquia': str(self.parroquia.pk),
            'nombre': 'Registro con estado inconsistente',
            'activo': 'on',
        })
        self.assertFalse(invalid_state_form.is_valid())

    def test_edit_form_keeps_current_inactive_catalog_values_selectable(self):
        expediente = self.crear_expediente()
        expediente.save()
        self.titular.activo = False
        self.titular.save()
        Titular.objects.create(nombre='Otro titular inactivo', activo=False)
        self.tipo_documento.activo = False
        self.tipo_documento.save()
        TipoDocumento.objects.create(
            nombre='Otro tipo inactivo',
            activo=False,
        )

        form = ExpedienteForm(instance=expediente)

        self.assertTrue(
            form.fields['titular'].queryset.filter(pk=self.titular.pk).exists(),
        )
        self.assertFalse(
            form.fields['titular'].queryset.exclude(pk=self.titular.pk).filter(
                activo=False,
            ).exists(),
        )
        self.assertTrue(
            form.fields['tipo_documento'].queryset.filter(
                pk=self.tipo_documento.pk,
            ).exists(),
        )
        self.assertFalse(
            form.fields['tipo_documento'].queryset.exclude(
                pk=self.tipo_documento.pk,
            ).filter(activo=False).exists(),
        )

    def test_titular_is_an_entity_with_a_name_and_legacy_id_is_not_displayed(self):
        titular = Titular.objects.create(
            nombre='INTU',
            documento_identidad='J-12345678-9',
        )

        self.assertEqual({'nombre', 'activo'}, set(TitularForm().fields))
        self.assertEqual('Nombre del titular', TitularForm().fields['nombre'].label)
        self.assertEqual('INTU', str(titular))

    def test_pdf_field_rejects_oversized_and_non_pdf_uploads(self):
        field = MultiplePDFField(required=False)
        oversized_pdf = SimpleUploadedFile(
            'large.pdf',
            b'%PDF-' + b'x' * (5 * 1024 * 1024),
            content_type='application/pdf',
        )
        invalid_pdf = SimpleUploadedFile(
            'not-a-pdf.pdf',
            b'not a PDF',
            content_type='application/pdf',
        )

        with self.assertRaises(ValidationError):
            field.clean([oversized_pdf])
        with self.assertRaises(ValidationError):
            field.clean([invalid_pdf])

    def test_module_pages_render_and_access_requires_permission(self):
        user_model = get_user_model()
        user = user_model.objects.create_user(
            username='document-user',
            password='test-password',
        )
        self.client.force_login(user)
        self.assertEqual(
            403,
            self.client.get(reverse('gestion_documental:dashboard')).status_code,
        )

        admin = user_model.objects.create_superuser(
            username='document-admin',
            email='document-admin@example.com',
            password='test-password',
        )
        self.client.force_login(admin)
        expediente = self.crear_expediente()
        expediente.save()
        urls = [
            reverse('gestion_documental:dashboard'),
            reverse('gestion_documental:lista'),
            reverse('gestion_documental:crear'),
            reverse('gestion_documental:detalle', args=[expediente.pk]),
            reverse('gestion_documental:editar', args=[expediente.pk]),
            reverse('gestion_documental:titulares'),
            reverse('gestion_documental:crear_titular'),
        ]

        for url in urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(200, response.status_code)
                self.assertContains(
                    response,
                    'aria-label="Regresar al centro de control"',
                )

        dashboard_response = self.client.get(
            reverse('gestion_documental:dashboard'),
        )
        self.assertNotContains(
            dashboard_response,
            reverse('auditoria:ver_bitacora'),
        )
        self.assertContains(
            self.client.get(reverse('home')),
            reverse('auditoria:ver_bitacora'),
        )

    def test_office_catalog_pages_and_parish_api_list_available_offices(self):
        admin = get_user_model().objects.create_superuser(
            username='office-admin',
            email='office-admin@example.com',
            password='test-password',
        )
        self.client.force_login(admin)
        office = OficinaRegistroPublico.objects.create(
            nombre='Registro de prueba',
            parroquia=self.parroquia,
        )
        OficinaRegistroPublico.objects.create(
            nombre='Oficina inactiva',
            parroquia=self.parroquia,
            activo=False,
        )
        other_parish = Parroquia.objects.create(
            nombre='Parroquia ajena',
            municipio=self.otro_municipio,
        )
        OficinaRegistroPublico.objects.create(
            nombre='Registro de otra parroquia',
            parroquia=other_parish,
        )

        list_response = self.client.get(
            reverse('gestion_documental:oficinas_registro_publico'),
        )
        create_response = self.client.get(
            reverse('gestion_documental:crear_oficina_registro_publico'),
        )
        api_response = self.client.get(
            reverse(
                'gestion_documental:api_oficinas_registro_publico',
                args=[self.parroquia.pk],
            ),
        )

        self.assertEqual(200, list_response.status_code)
        self.assertContains(list_response, office.nombre)
        self.assertEqual(200, create_response.status_code)
        self.assertContains(create_response, 'data-municipios-url')
        self.assertEqual(
            [{'id': office.pk, 'nombre': office.nombre}],
            api_response.json(),
        )

        save_response = self.client.post(
            reverse('gestion_documental:crear_oficina_registro_publico'),
            {
                'estado': self.estado.pk,
                'municipio': self.municipio.pk,
                'parroquia': self.parroquia.pk,
                'nombre': 'Nueva oficina',
                'activo': 'on',
            },
        )
        self.assertRedirects(
            save_response,
            reverse('gestion_documental:oficinas_registro_publico'),
        )
        self.assertTrue(
            OficinaRegistroPublico.objects.filter(
                nombre='Nueva oficina',
                parroquia=self.parroquia,
            ).exists(),
        )

    def test_dashboard_does_not_show_user_creation_message(self):
        admin = get_user_model().objects.create_superuser(
            username='message-admin',
            email='message-admin@example.com',
            password='test-password',
        )
        self.client.force_login(admin)

        create_response = self.client.post(
            reverse('users:crear_usuario'),
            {
                'username': 'new-system-user',
                'first_name': 'New',
                'last_name': 'User',
                'email': 'new-user@example.com',
                'telefono': '',
                'rol': 'user',
                'observacion': '',
                'user_permissions': [],
                'password1': 'SecureTestPass!2026',
                'password2': 'SecureTestPass!2026',
            },
        )
        self.assertEqual(302, create_response.status_code)

        dashboard_response = self.client.get(
            reverse('gestion_documental:dashboard'),
        )

        self.assertNotContains(
            dashboard_response,
            'ha sido registrado exitosamente',
        )

    def test_document_catalog_message_is_still_shown(self):
        admin = get_user_model().objects.create_superuser(
            username='catalog-message-admin',
            email='catalog-message-admin@example.com',
            password='test-password',
        )
        self.client.force_login(admin)

        create_response = self.client.post(
            reverse('gestion_documental:crear_titular'),
            {'nombre': 'Titular notificado'},
        )
        self.assertEqual(302, create_response.status_code)

        response = self.client.get(reverse('gestion_documental:titulares'))

        self.assertEqual(
            [('Titular "TITULAR NOTIFICADO" creado.', 'gestion_documental')],
            [
                (str(message), message.extra_tags)
                for message in response.context['messages']
            ],
        )
        self.assertContains(
            response,
            'Titular &quot;TITULAR NOTIFICADO&quot; creado.',
        )

    def test_invalid_date_range_does_not_show_unfiltered_records(self):
        admin = get_user_model().objects.create_superuser(
            username='date-filter-admin',
            email='date-filter-admin@example.com',
            password='test-password',
        )
        self.client.force_login(admin)
        expediente = self.crear_expediente()
        expediente.save()

        response = self.client.get(
            reverse('gestion_documental:dashboard'),
            {'fecha_desde': '2025-02-02', 'fecha_hasta': '2025-02-01'},
        )

        self.assertEqual(0, response.context['total_expedientes'])
        self.assertContains(response, 'La fecha final debe ser posterior a la inicial.')

    def test_dashboard_paginates_recent_expedientes_and_preserves_filters(self):
        admin = get_user_model().objects.create_superuser(
            username='recent-expedientes-admin',
            email='recent-expedientes-admin@example.com',
            password='test-password',
        )
        self.client.force_login(admin)
        expedientes = []
        for index in range(12):
            expediente = self.crear_expediente(
                numero_protocolo=f'PROTO-{index}',
                fecha_registro=date(2026, 1, 1),
            )
            expediente.save()
            expedientes.append(expediente)

        dashboard_url = reverse('gestion_documental:dashboard')
        response = self.client.get(
            dashboard_url,
            {'fecha_desde': '2026-01-01'},
        )
        first_page = response.context['pagina']

        self.assertEqual(12, response.context['total_expedientes'])
        self.assertEqual(10, first_page.paginator.per_page)
        self.assertEqual(10, len(first_page))
        self.assertEqual(expedientes[-1].pk, first_page[0].pk)
        self.assertNotIn(expedientes[0].pk, [expediente.pk for expediente in first_page])
        self.assertContains(response, 'fecha_desde=2026-01-01&amp;page=2')

        second_page_response = self.client.get(
            dashboard_url,
            {'fecha_desde': '2026-01-01', 'page': '2'},
        )
        second_page = second_page_response.context['pagina']
        self.assertEqual(2, second_page.number)
        self.assertEqual(2, len(second_page))
        self.assertEqual(
            {expedientes[0].pk, expedientes[1].pk},
            {expediente.pk for expediente in second_page},
        )

    def test_dashboard_graphs_are_collapsed_by_default(self):
        admin = get_user_model().objects.create_superuser(
            username='collapsed-dashboard-admin',
            email='collapsed-dashboard-admin@example.com',
            password='test-password',
        )
        self.client.force_login(admin)

        response = self.client.get(reverse('gestion_documental:dashboard'))
        details_tag = (
            response.content.decode()
            .split('<details', 1)[1]
            .split('>', 1)[0]
        )

        self.assertContains(response, 'Gráficas de expedientes')
        self.assertContains(response, 'Ver gráficas')
        self.assertNotIn(' open', details_tag)

    def test_dashboard_year_chart_groups_expedientes_and_shows_five_most_recent_years(self):
        admin = get_user_model().objects.create_superuser(
            username='year-chart-admin',
            email='year-chart-admin@example.com',
            password='test-password',
        )
        self.client.force_login(admin)
        for year in range(2020, 2027):
            self.crear_expediente(
                numero_protocolo=f'PROTO-{year}',
                fecha_registro=date(year, 1, 1),
            ).save()
        self.crear_expediente(
            numero_protocolo='PROTO-2026-2',
            fecha_registro=date(2026, 12, 31),
        ).save()

        response = self.client.get(reverse('gestion_documental:dashboard'))
        chart_years = response.context['por_anio']

        self.assertEqual(8, response.context['total_expedientes'])
        self.assertEqual(
            [(2026, 2), (2025, 1), (2024, 1), (2023, 1), (2022, 1)],
            [(item['label'], item['total']) for item in chart_years],
        )
        self.assertContains(response, 'Últimos 5 años con registros')
        self.assertContains(response, 'Expedientes por año de registro')

    def test_catalog_manager_can_add_and_deactivate_document_types(self):
        user = self.crear_usuario_con_permisos_catalogos(
            'regular-catalog-user',
            'user',
        )
        self.client.force_login(user)

        list_response = self.client.get(
            reverse('gestion_documental:tipos_documento'),
        )
        self.assertEqual(200, list_response.status_code)
        self.assertContains(list_response, 'Documento de propiedad')
        create_form_response = self.client.get(
            reverse('gestion_documental:crear_tipo_documento'),
        )
        self.assertEqual(200, create_form_response.status_code)

        create_response = self.client.post(
            reverse('gestion_documental:crear_tipo_documento'),
            {'nombre': 'Documento judicial', 'activo': 'on'},
        )
        self.assertRedirects(
            create_response,
            reverse('gestion_documental:tipos_documento'),
        )
        tipo_documento = TipoDocumento.objects.get(nombre='Documento judicial')
        self.assertTrue(tipo_documento.activo)

        edit_response = self.client.post(
            reverse(
                'gestion_documental:editar_tipo_documento',
                args=[tipo_documento.pk],
            ),
            {'nombre': 'Documento judicial'},
        )
        self.assertRedirects(
            edit_response,
            reverse('gestion_documental:tipos_documento'),
        )
        tipo_documento.refresh_from_db()
        self.assertFalse(tipo_documento.activo)

    def test_status_is_removed_from_new_expediente_ui_without_erasing_legacy_values(self):
        admin = get_user_model().objects.create_superuser(
            username='no-status-admin',
            email='no-status-admin@example.com',
            password='test-password',
        )
        self.client.force_login(admin)

        form_response = self.client.get(reverse('gestion_documental:crear'))
        self.assertEqual(200, form_response.status_code)
        self.assertNotContains(form_response, 'Estatus')
        self.assertNotIn('estatus', form_response.context['form'].fields)

        new_expediente = self.crear_expediente(
            estatus=None,
            superficie_m2=Decimal('1000.00'),
        )
        new_expediente.save()
        self.assertIsNone(new_expediente.estatus_id)

        legacy_expediente = self.crear_expediente()
        legacy_expediente.save()
        self.assertEqual(self.estatus.pk, legacy_expediente.estatus_id)
        detail_response = self.client.get(
            reverse('gestion_documental:detalle', args=[legacy_expediente.pk]),
        )
        self.assertNotContains(detail_response, 'Estatus')

    def test_expedientes_list_defaults_to_ten_and_accepts_page_size_choices(self):
        admin = get_user_model().objects.create_superuser(
            username='pagination-admin',
            email='pagination-admin@example.com',
            password='test-password',
        )
        self.client.force_login(admin)
        for index in range(12):
            self.crear_expediente(numero_protocolo=f'PROTO-{index}').save()

        list_url = reverse('gestion_documental:lista')
        response = self.client.get(list_url)
        self.assertTrue(
            response.context['filtros'].is_valid(),
            response.context['filtros'].errors,
        )
        self.assertEqual(10, response.context['pagina'].paginator.per_page)
        self.assertEqual(10, len(response.context['pagina']))
        self.assertContains(response, '?per_page=10&amp;page=2')

        second_page = self.client.get(
            list_url,
            {'per_page': '10', 'page': '2'},
        )
        self.assertEqual(2, len(second_page.context['pagina']))

        custom_page_size = self.client.get(list_url, {'per_page': '25'})
        self.assertEqual(25, custom_page_size.context['pagina'].paginator.per_page)
        self.assertEqual(12, len(custom_page_size.context['pagina']))

        invalid_page_size = self.client.get(list_url, {'per_page': '1000'})
        self.assertEqual(10, invalid_page_size.context['pagina'].paginator.per_page)
        self.assertContains(
            invalid_page_size,
            'El tamaño debe ser uno de 10, 25, 50, 100.',
        )
