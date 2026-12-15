"""
Panel del profesional (médico o enfermería).

- Buscar pacientes y ver su ficha, tratamientos, tomas, citas e incidentes (SOLO LECTURA).
- Agregar tratamientos a un paciente (única escritura permitida a enfermería y médico).
- Agenda de citas: solo el médico; ve las de los próximos 3 días (hoy y los 2 siguientes).
Cada consulta y cada escritura queda registrada en la bitácora de auditoría (solo inserción).
"""
import datetime

from django.contrib.auth.models import User
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Cita, EventoPanico, FichaCritica, Medicamento, PerfilUsuario, RegistroToma
from .panico import registrar
from .permissions import es_admin, es_medico, rol_de
from .serializers import (EventoPanicoResumenSerializer, FichaCriticaSerializer, MedicamentoSerializer,
                          limpiar_texto)

DIAS_AGENDA = 3


class EsProfesional(BasePermission):
    message = 'Solo el personal de salud puede acceder a esta sección.'

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and (es_medico(request.user) or es_admin(request.user)))


class EsMedico(BasePermission):
    message = 'Solo un médico puede gestionar la agenda de citas.'

    def has_permission(self, request, view):
        u = request.user
        return bool(u and u.is_authenticated and (es_admin(u) or rol_de(u) == PerfilUsuario.Rol.MEDICO))


def pacientes_qs():
    """Solo cuentas con rol paciente (no personal de salud ni administradores)."""
    return User.objects.filter(perfil__rol=PerfilUsuario.Rol.PACIENTE, is_staff=False, is_superuser=False, is_active=True)


def paciente_o_404(pk):
    return get_object_or_404(pacientes_qs(), pk=pk)


class CitaSerializer(serializers.ModelSerializer):
    paciente = serializers.PrimaryKeyRelatedField(queryset=pacientes_qs())
    pacienteNombre = serializers.CharField(source='paciente.first_name', read_only=True)
    profesionalNombre = serializers.CharField(source='profesional.first_name', read_only=True, default='')

    class Meta:
        model = Cita
        fields = ('id', 'paciente', 'pacienteNombre', 'profesional', 'profesionalNombre', 'fechaHora', 'motivo', 'estado', 'notas')
        read_only_fields = ('id', 'profesional', 'estado')

    def validate_motivo(self, value):
        value = limpiar_texto(value)
        if len(value) < 3:
            raise serializers.ValidationError('Indica el motivo de la cita.')
        return value

    def validate_notas(self, value):
        return limpiar_texto(value)

    def validate_fechaHora(self, value):
        if value < timezone.now():
            raise serializers.ValidationError('La cita debe ser a una fecha y hora futura.')
        return value


class PacientesView(APIView):
    """GET /pacientes/?search=texto — busca por nombre o correo. Sin texto, lista los primeros 30."""
    permission_classes = [IsAuthenticated, EsProfesional]

    def get(self, request):
        texto = ' '.join(str(request.query_params.get('search', '')).split())[:60]
        qs = pacientes_qs()
        if texto:
            qs = qs.filter(Q(first_name__icontains=texto) | Q(email__icontains=texto))
        qs = qs.order_by('first_name', 'id')[:30]
        abiertos = set(EventoPanico.objects.filter(estado='abierto', usuario__in=[u.pk for u in qs]).values_list('usuario_id', flat=True))
        registrar(request.user, None, 'buscar_pacientes', texto[:60])
        return Response([{'id': u.pk, 'nombre': u.first_name, 'email': u.email, 'emergenciaAbierta': u.pk in abiertos} for u in qs])


class PacienteDetalleView(APIView):
    """GET /pacientes/<id>/ — ficha, tratamientos (también los archivados), últimas tomas, citas e incidentes."""
    permission_classes = [IsAuthenticated, EsProfesional]

    def get(self, request, pk):
        paciente = paciente_o_404(pk)
        ficha, _ = FichaCritica.objects.get_or_create(usuario=paciente)
        meds = paciente.medicamentos.select_related('patologia').order_by('-activo', 'nombre')
        tomas = RegistroToma.objects.filter(medicamento__usuario=paciente).select_related('medicamento')[:50]
        citas = paciente.citas.select_related('profesional')
        registrar(request.user, paciente, 'ver_ficha', f'paciente:{paciente.pk}')
        return Response({
            'id': paciente.pk, 'nombre': paciente.first_name, 'email': paciente.email,
            'ficha': FichaCriticaSerializer(ficha).data,
            'tratamientos': MedicamentoSerializer(meds, many=True, context={'request': request}).data,
            'tomas': [{'medicamento': t.medicamento.nombre, 'estado': t.estado, 'dosis': t.dosis, 'fechaHora': t.fechaHora} for t in tomas],
            'citas': CitaSerializer(citas, many=True).data,
            'incidentes': EventoPanicoResumenSerializer(paciente.eventos_panico.all()[:20], many=True).data,
        })


class EsEnfermeria(BasePermission):
    message = 'Solo enfermería puede cambiar los horarios de las tomas de un paciente.'

    def has_permission(self, request, view):
        u = request.user
        return bool(u and u.is_authenticated and (es_admin(u) or rol_de(u) == PerfilUsuario.Rol.ENFERMERIA))


class PacienteTratamientoView(APIView):
    """POST /pacientes/<id>/tratamientos/ — SOLO el médico indica un tratamiento; queda en el pastillero del paciente."""
    permission_classes = [IsAuthenticated, EsMedico]

    def post(self, request, pk):
        paciente = paciente_o_404(pk)
        serializer = MedicamentoSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        med = serializer.save(usuario=paciente)
        registrar(request.user, paciente, 'crear_tratamiento', f'medicamento:{med.pk}')
        return Response(MedicamentoSerializer(med, context={'request': request}).data, status=status.HTTP_201_CREATED)


class PacienteHorarioView(APIView):
    """PATCH /pacientes/<id>/tratamientos/<mid>/ — enfermería cambia SOLO los horarios (horas) de las tomas."""
    permission_classes = [IsAuthenticated, EsEnfermeria]

    def patch(self, request, pk, mid):
        paciente = paciente_o_404(pk)
        med = get_object_or_404(Medicamento, pk=mid, usuario=paciente)
        extra = set(request.data.keys()) - {'horas'}
        if extra or 'horas' not in request.data:
            return Response({'horas': ['Solo se pueden cambiar los horarios (campo «horas»).']}, status=status.HTTP_400_BAD_REQUEST)
        serializer = MedicamentoSerializer(med, data={'horas': request.data['horas']}, partial=True, context={'request': request})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        registrar(request.user, paciente, 'cambiar_horario', f'medicamento:{med.pk}')
        return Response(MedicamentoSerializer(med, context={'request': request}).data)


class CitasView(APIView):
    """
    GET  /citas/  — agenda del médico: sus citas programadas de hoy y los 2 días siguientes (3 días).
    POST /citas/  — agenda una cita para un paciente.
    """
    permission_classes = [IsAuthenticated, EsMedico]

    def get(self, request):
        hoy = timezone.localdate()
        zona = timezone.get_current_timezone()
        desde = timezone.make_aware(datetime.datetime.combine(hoy, datetime.time.min), zona)
        hasta = desde + datetime.timedelta(days=DIAS_AGENDA)
        qs = Cita.objects.filter(estado=Cita.Estado.PROGRAMADA, fechaHora__gte=desde, fechaHora__lt=hasta).select_related('paciente')
        if not es_admin(request.user):
            qs = qs.filter(profesional=request.user)
        registrar(request.user, None, 'ver_agenda', f'{hoy.isoformat()}+{DIAS_AGENDA}d')
        return Response({'desde': hoy.isoformat(), 'dias': DIAS_AGENDA, 'citas': CitaSerializer(qs, many=True).data})

    def post(self, request):
        serializer = CitaSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        cita = serializer.save(profesional=request.user)
        registrar(request.user, cita.paciente, 'crear_cita', f'cita:{cita.pk}')
        return Response(CitaSerializer(cita).data, status=status.HTTP_201_CREATED)
