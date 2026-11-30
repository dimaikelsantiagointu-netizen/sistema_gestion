import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# 1. CONFIGURACIÓN BÁSICA Y DIRECTORIOS
BASE_DIR = Path(__file__).resolve().parent.parent.parent
SECRET_KEY = os.getenv('SECRET_KEY', 'django-insecure-clave-temporal-cambiar-en-produccion')
DEBUG = os.getenv('DEBUG', 'False') == 'True' 

ALLOWED_HOSTS = ['192.168.0.102', 'localhost', '127.0.0.1']

# 2. DEFINICIÓN DE APLICACIONES
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'django.contrib.humanize',
    
    # APPS LOCALES
    'apps.users',
    'apps.recibos.apps.RecibosConfig',
    'apps.sellos',
    'apps.beneficiarios',
    'apps.personal',
    'apps.contratos', 
    'apps.territorio',
    'apps.gestion_documental.apps.GestionDocumentalConfig',
    'apps.facturacion.apps.FacturacionConfig',
    'apps.auditoria', 
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    # Middleware de Auditoría al final para capturar el usuario autenticado correctamente
    'apps.auditoria.middleware.AuditoriaMiddleware', 
]

ROOT_URLCONF = 'sistema_gestion.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [os.path.join(BASE_DIR, 'templates')],        
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'sistema_gestion.wsgi.application'

# 3. BASE DE DATOS
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql', 
        'NAME': os.environ.get('DB_NAME', 'django_default_db'), 
        'USER': os.environ.get('DB_USER', 'postgres'),  
        'PASSWORD': os.environ.get('DB_PASSWORD', '123456'), 
        'HOST': os.environ.get('DB_HOST', 'localhost'),
        'PORT': os.environ.get('DB_PORT', '5432'),
    }
}

# 4. AUTENTICACIÓN Y LOCALIZACIÓN
LOGIN_URL = 'login' 
LOGIN_REDIRECT_URL = 'home'
LOGOUT_REDIRECT_URL = 'login' 
AUTH_USER_MODEL = 'users.Usuario'

LANGUAGE_CODE = 'es-ve'
TIME_ZONE = 'America/Caracas'
USE_I18N = True
USE_L10N = True
USE_TZ = True

# 5. ARCHIVOS ESTÁTICOS Y MEDIA
STATIC_URL = 'static/'
STATICFILES_DIRS = [os.path.join(BASE_DIR, 'static'),]
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_URL = '/media/'
MEDIA_ROOT = os.path.join(BASE_DIR, 'media')
PRIVATE_MEDIA_ROOT = Path(
    os.getenv('PRIVATE_MEDIA_ROOT', BASE_DIR / 'private_media'),
)

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# 6. SEGURIDAD Y SESIÓN
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_AGE = 300  # 5 minutos
SESSION_SAVE_EVERY_REQUEST = True

# ==============================================================================
# 7. CONFIGURACIÓN DE LOGGING (SISTEMA DE CANALES INDEPENDIENTES)
# ==============================================================================

LOGS_DIR = os.path.join(BASE_DIR, 'logs')
if not os.path.exists(LOGS_DIR):
    os.makedirs(LOGS_DIR)

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False, 
    'formatters': {
        'estandar': {
            'format': '[{asctime}] {levelname} [{name}] {message}',
            'style': '{',
        },
    },
    'handlers': {
        'h_recibos': {
            'level': 'INFO',
            'class': 'logging.FileHandler',
            'filename': os.path.join(LOGS_DIR, 'recibos.log'),
            'formatter': 'estandar',
        },
        'h_auditoria': {
            'level': 'INFO',
            'class': 'logging.FileHandler',
            'filename': os.path.join(LOGS_DIR, 'auditoria_global.log'),
            'formatter': 'estandar',
        },
        'console': {
            'level': 'INFO',
            'class': 'logging.StreamHandler',
            'formatter': 'estandar',
        },
    },
    'loggers': {
        # BLOQUEO DE PROPAGACIÓN NIVEL DIOS
        'CH_RECIBOS': {
            'handlers': ['h_recibos'], 
            'level': 'INFO',
            'propagate': False, # Detiene el viaje hacia arriba
        },
        # Aseguramos que el logger 'django' no esté capturando tus loggers personalizados
        'django': {
            'handlers': ['console'],
            'level': 'WARNING',
            'propagate': False,
        },
    },
    # CONFIGURACIÓN ROOT: Solo la auditoría global vive aquí
    'root': {
        'handlers': ['h_auditoria'],
        'level': 'INFO',
    },
}