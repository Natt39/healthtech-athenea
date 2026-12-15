import datetime
import logging

from django.contrib.auth.models import update_last_login
from django.db import IntegrityError
from django.db.models import Prefetch
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.reverse import reverse
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenRefreshView

from .exceptions import ConflictoToma
from .models import EventoPanico, FichaCritica, Medicamento, RegistroToma
from .horarios import horas_confirmadas, vigente
from .panico import DIAS, activar_panico, registrar
from .permissions import IsOwnerOrMedicoReadOnly, es_admin, es_medico
from .serializers import (EventoPanicoResumenSerializer, EventoPanicoSerializer, FichaCriticaSerializer,
                          LoginSerializer, MedicamentoSerializer, RegistroTomaSerializer,
                          RegistroUsuarioSerializer, SintomaSerializer, UsuarioSerializer)

logger = logging.getLogger(__name__)


def home_view(request):
    return JsonResponse({'ok': True, 'status': 200, 'data': {
        'nombre': 'HealthTech by Athenea API', 'version': 'v1', 'api': '/api/v1/', 'admin': '/admin/'}})


def emitir_tokens(user):
    refresh = RefreshToken.for_user(user)
    return {'access': str(refresh.access_token), 'refresh': str(refresh),
            'usuario': UsuarioSerializer(user).data}


# ================================================================ Raíz de la API
class ApiRootView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = []

    def get(self, request):
        r = lambda nombre: reverse(nombre, request=request)  # noqa: E731
        return Response({
            'auth': {'registro': r('auth-registro'), 'login': r('auth-login'),
                     'refresh': r('auth-refresh'), 'logout': r('auth-logout'), 'perfil': r('auth-perfil')},
            'medicamentos': r('medicamento-list'),
            'tomas': r('registrotoma-list'),
            'ficha': r('ficha'),
            'panico': r('panico-list'),
        })


# ================================================================ Autenticación (JWT)
class RegistroView(GenericAPIView):
    serializer_class = RegistroUsuarioSerializer
    permission_classes = [AllowAny]
    authentication_classes = []  # un token vencido no debe impedir registrarse
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'registro'

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return Response(emitir_tokens(user), status=status.HTTP_201_CREATED)


class LoginView(GenericAPIView):
    serializer_class = LoginSerializer
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'login'  # 5/min por IP: frena la fuerza bruta

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data['user']
        update_last_login(None, user)
        return Response(emitir_tokens(user), status=status.HTTP_200_OK)


class RefrescarTokenView(TokenRefreshView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'refresh'


class LogoutView(APIView):
    """Invalida el refresh token (blacklist) para que no pueda reutilizarse."""

    def post(self, request):
        refresh = request.data.get('refresh')
        if not refresh or not isinstance(refresh, str):
            raise ValidationError({'refresh': ['Este campo es requerido.']})
        try:
            token = RefreshToken(refresh)
        except TokenError:
            raise ValidationError({'refresh': ['Token de refresco inválido o ya utilizado.']})
        if str(token.get('user_id')) != str(request.user.pk):
            raise PermissionDenied('Ese token no pertenece a tu sesión.')
        token.blacklist()
        return Response({'mensaje': 'Sesión cerrada correctamente.'}, status=status.HTTP_200_OK)


class PerfilView(APIView):
    def get(self, request):
        return Response(UsuarioSerializer(request.user).data)


# ================================================================ CRUD protegido por dueño/rol
class MisRecursosMixin:
    """
    - Paciente: solo ve y modifica lo suyo (lo ajeno responde 404, sin revelar que existe).
    - Profesional: NO accede por aquí. Solo ve datos de un paciente a través de un incidente
      de pánico abierto (ver PanicoViewSet). Así se aplica el principio de mínimo privilegio.
    - Admin: acceso total.
    """
    permission_classes = [IsAuthenticated, IsOwnerOrMedicoReadOnly]
    campo_propietario = 'usuario'
    filtro_extra = {'usuario': 'usuario'}  # ?usuario=<id> (solo admin)

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if not es_admin(user):
            return qs.filter(**{self.campo_propietario: user})
        for parametro, campo in self.filtro_extra.items():
            valor = self.request.query_params.get(parametro)
            if valor and valor.isdigit():
                qs = qs.filter(**{campo: int(valor)})
        return qs

    def destroy(self, request, *args, **kwargs):
        self.perform_destroy(self.get_object())
        return Response({'mensaje': 'Recurso eliminado correctamente.'}, status=status.HTTP_200_OK)


class MedicamentoViewSet(MisRecursosMixin, viewsets.ModelViewSet):
    queryset = Medicamento.objects.select_related('usuario', 'patologia')
    serializer_class = MedicamentoSerializer
    search_fields = ('nombre', 'patologia__nombre')
    ordering_fields = ('nombre', 'horaProgramada', 'proximoControl')

    def get_queryset(self):
        # Optimización: una sola consulta extra trae las tomas de hoy de todos los medicamentos de la página.
        hoy = timezone.localdate()
        tomas_hoy = RegistroToma.objects.filter(estado='tomada', fechaHora__date=hoy)
        return super().get_queryset().prefetch_related(Prefetch('tomas', queryset=tomas_hoy, to_attr='tomas_hoy'))

    def create(self, request, *args, **kwargs):
        # Los tratamientos los indica el médico (POST /pacientes/<id>/tratamientos/); el paciente no los crea.
        if not es_admin(request.user):
            raise PermissionDenied('Los tratamientos los indica tu médico. Tú puedes cambiar los horarios de tus tomas.')
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        serializer.save(usuario=self.request.user)

    def update(self, request, *args, **kwargs):
        self.get_object()                                  # 404 si el tratamiento es de otra persona
        # El paciente solo puede cambiar los horarios (horas) de sus tomas; nombre, unidad y dosis son del médico.
        if not es_admin(request.user):
            extra = set(request.data.keys()) - {'horas'}
            if extra or 'horas' not in request.data:
                raise ValidationError({'horas': ['Solo puedes cambiar los horarios de tus tomas (campo «horas»).']})
            kwargs['partial'] = True
        return super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        """
        Paciente: no puede eliminar un tratamiento en curso. Al terminar, «eliminar» lo archiva (activo=False):
        sale de su lista pero el tratamiento y todas sus tomas quedan en el historial.
        Administrador: eliminación definitiva (derecho de eliminación de datos).
        """
        medicamento = self.get_object()
        if es_admin(request.user):
            medicamento.delete()
            return Response({'mensaje': 'Recurso eliminado correctamente.'}, status=status.HTTP_200_OK)
        if vigente(medicamento):
            raise ValidationError({'estado': ['No puedes eliminar un tratamiento en curso. Podrás eliminarlo cuando termine y quedará en tu historial.']})
        if medicamento.activo:
            medicamento.activo = False
            medicamento.save(update_fields=['activo'])
        return Response({'mensaje': 'Tratamiento eliminado de tu lista. Queda guardado en tu historial.'}, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='confirmar')
    def confirmar(self, request, pk=None):
        """
        Confirma UNA toma del día. Con varias tomas diarias el cliente envía {"hora": "14:00"};
        si no la envía se confirma la primera pendiente. Confirmar dos veces la misma toma da 409.
        """
        medicamento = self.get_object()
        hoy = timezone.localdate()
        if not vigente(medicamento, hoy):
            raise ValidationError({'estado': ['Este tratamiento ya terminó o está inactivo.']})
        horas = medicamento.horas_del_dia()
        hechas = horas_confirmadas(medicamento, hoy)
        pedida = request.data.get('hora') if hasattr(request.data, 'get') else None
        if pedida:
            if pedida not in horas:
                raise ValidationError({'hora': [f'Esa hora no pertenece al tratamiento. Horas válidas: {", ".join(horas)}.']})
            if pedida in hechas:
                raise ConflictoToma()                      # anti sobredosificación accidental
            hora = pedida
        else:
            pendientes = [h for h in horas if h not in hechas]
            if not pendientes:
                raise ConflictoToma()
            hora = pendientes[0]
        dia = DIAS[hoy.weekday()]
        dosis = (medicamento.horarioSemanal or {}).get(dia, '')
        RegistroToma.objects.create(medicamento=medicamento, dosis=dosis or '', estado=RegistroToma.Estado.TOMADA,
                                    horaProgramada=datetime.time(*map(int, hora.split(':'))))
        medicamento.fechaUltimaConfirmacion = hoy
        medicamento.confirmadaHoy = set(horas) <= (hechas | {hora})
        medicamento.save(update_fields=['confirmadaHoy', 'fechaUltimaConfirmacion'])
        medicamento = self.get_queryset().get(pk=medicamento.pk)      # recarga con las tomas de hoy
        return Response(self.get_serializer(medicamento).data, status=status.HTTP_200_OK)


class RegistroTomaViewSet(MisRecursosMixin, viewsets.ModelViewSet):
    queryset = RegistroToma.objects.select_related('medicamento__usuario')
    serializer_class = RegistroTomaSerializer
    campo_propietario = 'medicamento__usuario'
    filtro_extra = {'usuario': 'medicamento__usuario'}
    ordering_fields = ('fechaHora',)
    search_fields = ('medicamento__nombre',)

    def get_queryset(self):
        qs = super().get_queryset()
        med = self.request.query_params.get('medicamento')
        if med and med.isdigit():  # los pacientes también pueden filtrar por su medicamento
            qs = qs.filter(medicamento_id=int(med))
        return qs


# ================================================================ Ficha crítica de emergencia
class FichaCriticaView(APIView):
    """GET/PUT de MI ficha. Si no existe, se crea vacía (get_or_create)."""

    def get(self, request):
        ficha, _ = FichaCritica.objects.get_or_create(usuario=request.user)
        return Response(FichaCriticaSerializer(ficha).data)

    def put(self, request):
        ficha, _ = FichaCritica.objects.get_or_create(usuario=request.user)
        serializer = FichaCriticaSerializer(ficha, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


# ================================================================ Botón de pánico
class PanicoViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """
    - Paciente:  POST /panico/ (activa), GET /panico/ (sus incidentes), POST /panico/<id>/cerrar/.
    - Profesional: GET /panico/ (SOLO incidentes abiertos, resumen) y GET /panico/<id>/ (solo si está
      abierto; entrega ficha + medicación en SOLO LECTURA y deja registro en la auditoría).
      Cualquier intento de crear o cerrar incidentes responde 403.
    """
    permission_classes = [IsAuthenticated]
    queryset = EventoPanico.objects.select_related('usuario')

    def get_throttles(self):
        if self.action == 'create':
            self.throttle_scope = 'panico'
            return [ScopedRateThrottle()]
        return super().get_throttles()

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if es_admin(user):
            return qs
        if es_medico(user):
            return qs.filter(estado=EventoPanico.Estado.ABIERTO)
        return qs.filter(usuario=user)

    def get_serializer_class(self):
        if self.action == 'list' and (es_medico(self.request.user) or es_admin(self.request.user)):
            return EventoPanicoResumenSerializer
        return EventoPanicoSerializer

    def create(self, request):
        if es_medico(request.user):
            raise PermissionDenied('Un profesional no puede activar el botón de pánico de un paciente.')
        datos = SintomaSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        try:
            evento, creado = activar_panico(request.user, datos.validated_data['sintomaReportado'])
        except IntegrityError:  # dos pulsaciones simultáneas: gana la primera
            evento, creado = request.user.eventos_panico.filter(estado='abierto').first(), False
        return Response(EventoPanicoSerializer(evento).data,
                        status=status.HTTP_201_CREATED if creado else status.HTTP_200_OK)

    def retrieve(self, request, *args, **kwargs):
        evento = self.get_object()
        if evento.usuario_id == request.user.pk:
            return Response(EventoPanicoSerializer(evento).data)
        # Profesional (o administrador): vista de solo lectura con lo necesario para orientar.
        ficha, _ = FichaCritica.objects.get_or_create(usuario=evento.usuario)
        registrar(request.user, evento.usuario, 'ver_incidente', f'evento:{evento.pk}')
        datos = EventoPanicoSerializer(evento).data
        datos['paciente'] = evento.usuario.first_name
        datos['ficha'] = FichaCriticaSerializer(ficha).data
        return Response(datos)

    @action(detail=True, methods=['post'], url_path='cerrar')
    def cerrar(self, request, pk=None):
        evento = self.get_object()
        if evento.usuario_id != request.user.pk:
            raise PermissionDenied('Solo la persona que activó el incidente puede cerrarlo.')
        if evento.estado == EventoPanico.Estado.CERRADO:
            raise ValidationError({'estado': ['El incidente ya estaba cerrado.']})
        evento.estado = EventoPanico.Estado.CERRADO
        evento.fechaCierre = timezone.now()
        evento.save(update_fields=['estado', 'fechaCierre'])
        registrar(request.user, request.user, 'cerrar_panico', f'evento:{evento.pk}')
        return Response(EventoPanicoSerializer(evento).data)
