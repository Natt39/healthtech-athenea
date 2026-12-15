from django.contrib import admin

from .models import (AuditoriaAcceso, EventoPanico, FichaCritica, Medicamento, PerfilUsuario, Patologia,
                     RegistroToma)


@admin.register(PerfilUsuario)
class PerfilUsuarioAdmin(admin.ModelAdmin):
    """Aquí el administrador asigna el rol «profesional» (el registro público siempre crea pacientes)."""
    list_display = ('usuario', 'rol', 'creado')
    list_filter = ('rol',)
    search_fields = ('usuario__username', 'usuario__first_name')


@admin.register(Patologia)
class PatologiaAdmin(admin.ModelAdmin):
    search_fields = ('nombre',)


@admin.register(Medicamento)
class MedicamentoAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'usuario', 'patologia', 'horaProgramada', 'activo')
    search_fields = ('nombre', 'usuario__username')


@admin.register(RegistroToma)
class RegistroTomaAdmin(admin.ModelAdmin):
    list_display = ('medicamento', 'estado', 'fechaHora')
    list_filter = ('estado',)


@admin.register(FichaCritica)
class FichaCriticaAdmin(admin.ModelAdmin):
    list_display = ('usuario', 'grupoSanguineo', 'contactoNombre', 'actualizado')


@admin.register(EventoPanico)
class EventoPanicoAdmin(admin.ModelAdmin):
    list_display = ('id', 'usuario', 'estado', 'fechaActivacion')
    list_filter = ('estado',)


@admin.register(AuditoriaAcceso)
class AuditoriaAccesoAdmin(admin.ModelAdmin):
    """Solo lectura: la bitácora no se edita ni se borra desde el panel."""
    list_display = ('timestamp', 'actor', 'accion', 'paciente', 'recurso')
    list_filter = ('accion',)

    def has_add_permission(self, request): return False
    def has_change_permission(self, request, obj=None): return False
    def has_delete_permission(self, request, obj=None): return False


from .models import Cita  # noqa: E402


@admin.register(Cita)
class CitaAdmin(admin.ModelAdmin):
    list_display = ('paciente', 'profesional', 'fechaHora', 'motivo', 'estado')
    list_filter = ('estado',)
    search_fields = ('paciente__username', 'paciente__first_name', 'motivo')
