from django.urls import path

from . import views


app_name = 'facturacion'

urlpatterns = [
    path('', views.lista_facturas, name='lista'),
    path('nueva/', views.crear_factura, name='crear'),
    path('desde-recibo/', views.seleccionar_recibo, name='seleccionar_recibo'),
    path('<int:pk>/', views.detalle_factura, name='detalle'),
    path('<int:pk>/editar/', views.editar_factura, name='editar'),
    path('<int:pk>/imprimir/', views.imprimir_factura, name='imprimir'),
]
