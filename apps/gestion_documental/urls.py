from django.urls import path

from . import views

app_name = 'gestion_documental'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('expedientes/', views.lista_expedientes, name='lista'),
    path('expedientes/nuevo/', views.crear_expediente, name='crear'),
    path('expedientes/<int:pk>/', views.detalle_expediente, name='detalle'),
    path('expedientes/<int:pk>/editar/', views.editar_expediente, name='editar'),
    path(
        'expedientes/<int:pk>/archivos/<int:archivo_id>/descargar/',
        views.descargar_archivo,
        name='descargar_archivo',
    ),
    path(
        'expedientes/<int:pk>/archivos/<int:archivo_id>/eliminar/',
        views.eliminar_archivo,
        name='eliminar_archivo',
    ),
    path('titulares/', views.lista_titulares, name='titulares'),
    path('titulares/nuevo/', views.crear_titular, name='crear_titular'),
    path('titulares/<int:pk>/editar/', views.editar_titular, name='editar_titular'),
    path(
        'oficinas-registro-publico/',
        views.lista_oficinas_registro_publico,
        name='oficinas_registro_publico',
    ),
    path(
        'oficinas-registro-publico/nueva/',
        views.crear_oficina_registro_publico,
        name='crear_oficina_registro_publico',
    ),
    path(
        'oficinas-registro-publico/<int:pk>/editar/',
        views.editar_oficina_registro_publico,
        name='editar_oficina_registro_publico',
    ),
    path(
        'tipos-documento/',
        views.lista_tipos_documento,
        name='tipos_documento',
    ),
    path(
        'tipos-documento/nuevo/',
        views.crear_tipo_documento,
        name='crear_tipo_documento',
    ),
    path(
        'tipos-documento/<int:pk>/editar/',
        views.editar_tipo_documento,
        name='editar_tipo_documento',
    ),
    path(
        'api/municipios/<int:estado_id>/',
        views.api_municipios,
        name='api_municipios',
    ),
    path(
        'api/parroquias/<int:municipio_id>/',
        views.api_parroquias,
        name='api_parroquias',
    ),
    path(
        'api/comunas/<int:parroquia_id>/',
        views.api_comunas,
        name='api_comunas',
    ),
    path(
        'api/oficinas-registro-publico/<int:parroquia_id>/',
        views.api_oficinas_registro_publico,
        name='api_oficinas_registro_publico',
    ),
]
