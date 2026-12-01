from django.contrib import admin
from django.urls import path, include
from apps.users.views import DashboardView
from django.conf import settings
from django.conf.urls.static import static

urlpatterns = [
    # 1. Administración
    path('admin/', admin.site.urls),
    
    # 2. Autenticación
    path('accounts/', include('django.contrib.auth.urls')),
    
    # 3. El Dashboard (Home)
    path('', DashboardView.as_view(), name='home'),
    
    # 4. Aplicaciones de Usuario y Nómina
    path('users/', include('apps.users.urls', namespace='users')),
    path('personal/', include('apps.personal.urls', namespace='personal')),
    path('recibos/', include('apps.recibos.urls', namespace='recibos')),
    
    # 5. Gestión de Beneficiarios y Contratos
    path('beneficiarios/', include('apps.beneficiarios.urls', namespace='beneficiarios')),
    path('contratos/', include('apps.contratos.urls', namespace='contratos')),
    path(
        'gestion-documental/',
        include('apps.gestion_documental.urls', namespace='gestion_documental'),
    ),
    path(
        'facturacion/',
        include('apps.facturacion.urls', namespace='facturacion'),
    ),
    path('sellos/', include('apps.sellos.urls', namespace='sellos')),
    
    # 6. Módulo de Seguridad y Auditoría (NUEVO)
    path('auditoria/', include('apps.auditoria.urls', namespace='auditoria')),
    
    # 7. Configuración de Infraestructura Geográfica
    path('configuracion-territorio/', include('apps.territorio.urls')),
    
    # Gestor de bienes temporalmente deshabilitado
    # path('bienes/', include('apps.bienes.urls', namespace='bienes')),

] 

# Configuración para archivos media (Expedientes Digitales)
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)