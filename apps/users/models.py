from django.contrib.auth.models import AbstractUser, Permission
from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver

class Usuario(AbstractUser):
    ADMIN = 'admin'
    USER = 'user'
    SUPERADMIN = 'superadmin'
    
    ROLES_CHOICES = [
        (SUPERADMIN, 'SuperUsuario'),
        (ADMIN, 'Administrador'),
        (USER, 'Usuario'),
    ]
    
    rol = models.CharField(
        max_length=15, 
        choices=ROLES_CHOICES, 
        default=USER,
        verbose_name="Rol del sistema"
    )
    
    # Campo Cédula eliminado según tu solicitud
    telefono = models.CharField(max_length=20, verbose_name="Teléfono", null=True, blank=True)
    
    # NUEVO CAMPO: Observación
    observacion = models.TextField(verbose_name="Observación", null=True, blank=True)

    class Meta:
        permissions = [
            ("ver_gestor_recibos", "Acceso al Gestor de Recibos"),
            ("ver_gestor_clientes", "Acceso al Gestor de Atención Comunitaria"),
            ("ver_gestor_pagos", "Acceso al Sistema de Pagos"),
            ("ver_gestor_contratos", "Acceso al Gestor de Contratos"),
            ("ver_gestor_sellos", "Acceso al Gestor de Sellos"),
            ("ver_gestor_expedientes", "Acceso a la Gestión de Expedientes"),
            ("ver_gestor_documental", "Acceso al Módulo de Gestión Documental"),
            (
                "gestionar_catalogos_documentales",
                "Administrar catálogos de Gestión Documental",
            ),
            ("ver_gestor_bienes", "Acceso al Gestor de Bienes"),
            ("ver_gestion_geografica", "Acceso a la Gestión Geográfica"),
            ("ver_gestor_personal", "Acceso al Gestor de Personal"),
            ("ver_gestor_facturacion", "Acceso al Módulo de Facturación"),
        ]

    def __str__(self):
        return f"{self.username} ({self.get_rol_display()})"

# --- SEÑAL ACTUALIZADA ---
@receiver(post_save, sender=Usuario)
def configurar_superusuario_nuevo(sender, instance, created, **kwargs):
    if created and instance.is_superuser:
        # 1. Asignar el rol visual (si no lo tiene)
        if instance.rol != Usuario.SUPERADMIN:
            Usuario.objects.filter(pk=instance.pk).update(rol=Usuario.SUPERADMIN)

        # 2. Asignar todos los permisos personalizados definidos en el Meta
        codigos_permisos = [p[0] for p in instance._meta.permissions]
        permisos = Permission.objects.filter(codename__in=codigos_permisos)
        instance.user_permissions.add(*permisos)