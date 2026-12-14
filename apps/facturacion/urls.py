from django.urls import path

from . import views


app_name = 'facturacion'

urlpatterns = [
    path('', views.lista_facturas, name='lista'),
    path(
        'exportar/excel/',
        views.exportar_facturas_excel,
        name='exportar_excel',
    ),
    path(
        'exportar/pdf/',
        views.exportar_facturas_pdf,
        name='exportar_pdf',
    ),
    path('nueva/', views.crear_factura, name='crear'),
    path('desde-recibo/', views.seleccionar_recibo, name='seleccionar_recibo'),
    path('clientes/', views.lista_clientes, name='clientes'),
    path('clientes/nuevo/', views.crear_cliente, name='crear_cliente'),
    path(
        'clientes/<int:pk>/editar/',
        views.editar_cliente,
        name='editar_cliente',
    ),
    path(
        'clientes/<int:pk>/rif/',
        views.descargar_rif_cliente,
        name='descargar_rif',
    ),
    path('tipos-items/', views.lista_tipos_items, name='tipos_items'),
    path(
        'tipos-items/nuevo/',
        views.crear_tipo_item,
        name='crear_tipo_item',
    ),
    path(
        'tipos-items/<int:pk>/editar/',
        views.editar_tipo_item,
        name='editar_tipo_item',
    ),
    path('<int:pk>/', views.detalle_factura, name='detalle'),
    path('<int:pk>/editar/', views.editar_factura, name='editar'),
    path('<int:pk>/anular/', views.anular_factura, name='anular'),
    path(
        '<int:pk>/revertir-anticipo/',
        views.revertir_anticipo,
        name='revertir_anticipo',
    ),
    path('<int:pk>/imprimir/', views.imprimir_factura, name='imprimir'),
]
