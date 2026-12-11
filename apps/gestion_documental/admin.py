from django.contrib import admin

from .models import (
    ArchivoExpediente,
    Expediente,
    OficinaRegistroPublico,
    Titular,
    TipoDocumento,
)


class ArchivoExpedienteInline(admin.TabularInline):
    model = ArchivoExpediente
    extra = 0
    readonly_fields = ('fecha_subida',)


@admin.register(Expediente)
class ExpedienteAdmin(admin.ModelAdmin):
    list_display = (
        'codigo',
        'tipo_documento',
        'titular',
        'oficina_registro_publico',
        'estado',
        'fecha_registro',
        'superficie_m2',
    )
    list_filter = ('estado', 'tipo_documento', 'fecha_registro')
    search_fields = (
        'codigo',
        'titular__nombre',
        'oficina_registro_publico__nombre',
        'tipo_documento__nombre',
        'nombre_libro',
        'numero_protocolo',
        'numero_tomo',
        'numero_folio',
    )
    readonly_fields = ('codigo', 'fecha_creacion', 'fecha_actualizacion')
    exclude = ('estatus',)
    inlines = [ArchivoExpedienteInline]


@admin.register(Titular)
class TitularAdmin(admin.ModelAdmin):
    fields = ('nombre', 'activo')
    list_display = ('nombre', 'activo')
    list_filter = ('activo',)
    search_fields = ('nombre',)


@admin.register(OficinaRegistroPublico)
class OficinaRegistroPublicoAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'parroquia', 'activo')
    list_filter = ('activo', 'parroquia__municipio__estado')
    search_fields = ('nombre', 'parroquia__nombre')


@admin.register(TipoDocumento)
class TipoDocumentoAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'activo')
    list_filter = ('activo',)
    search_fields = ('nombre',)
