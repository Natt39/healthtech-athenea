import datetime
import re
from datetime import timedelta

from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.utils import timezone
from rest_framework import serializers

from .exceptions import CredencialesIncorrectas
from .models import EventoPanico, FichaCritica, Medicamento, Patologia, RegistroToma
from .horarios import HORA_RE, MAX_TOMAS_POR_DIA, horas_confirmadas, vigente
from .panico import DIAS, NUMERO_EMERGENCIA
from .permissions import es_admin, rol_de

# Dosis válidas: 1 | 1,5 | 1/2 | 1+1/4  (vacío = sin dosis ese día)
DOSIS_RE = re.compile(r'^(?:\d{1,4}(?:[.,]\d{1,2})?|[1-9]\d?/[1-9]\d?|\d{1,2}\+[1-9]\d?/[1-9]\d?)$')
# Sanitización de texto libre: sin etiquetas HTML ni caracteres de control.
PROHIBIDOS_RE = re.compile(r'[<>\x00-\x08\x0b\x0c\x0e-\x1f]')


def limpiar_texto(valor):
    """Rechaza < > y caracteres de control (anti XSS/inyección) y normaliza espacios."""
    valor = str(valor)
    if PROHIBIDOS_RE.search(valor):
        raise serializers.ValidationError('No se permiten los caracteres < > ni caracteres de control.')
    return ' '.join(valor.split())


DOSIS_MAXIMA = 10   # comprimidos por toma: más que esto casi seguro es un error de digitación


def valor_numerico_dosis(texto):
    """'1+1/2' -> 1.5 ; '1/4' -> 0.25 ; '2' -> 2.0  (el texto ya pasó DOSIS_RE)."""
    entero, _, fraccion = texto.replace(',', '.').partition('+') if '+' in texto else ('0', '', texto.replace(',', '.'))
    if '/' in fraccion:
        num, den = fraccion.split('/')
        return float(entero) + int(num) / int(den)
    return float(entero) + float(fraccion or 0)


# Unidades de dosis que indica el médico (desplegable): cantidad máxima por toma de cada una.
UNIDADES_DOSIS = {'mg': 5000, 'ml': 100, 'puff': 10}


def maximo_dosis(unidad):
    """Máximo por toma según la unidad. Tratamientos antiguos (p. ej. «4 mg» de presentación) usan comprimidos."""
    return UNIDADES_DOSIS.get(str(unidad or '').strip().lower(), DOSIS_MAXIMA)


def validar_dosis(valor, maximo=DOSIS_MAXIMA, etiqueta='comprimidos'):
    texto = '' if valor is None else str(valor).strip()
    if isinstance(valor, bool):
        raise serializers.ValidationError('Dosis inválida.')
    if texto and not DOSIS_RE.match(texto):
        raise serializers.ValidationError(f'Dosis inválida: "{texto}". Usa formatos como 1, 1/2 o 1+1/4.')
    if texto and not 0 < valor_numerico_dosis(texto) <= maximo:
        # Corrección encontrada en la prueba CP-05: antes la dosis "0" se aceptaba.
        raise serializers.ValidationError(f'La dosis debe ser mayor que 0 y de hasta {maximo} {etiqueta}.')
    return texto


# ---------------------------------------------------------------- Usuarios / auth
class UsuarioSerializer(serializers.ModelSerializer):
    nombre = serializers.CharField(source='first_name', read_only=True)
    rol = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ('id', 'nombre', 'email', 'rol')
        read_only_fields = fields

    def get_rol(self, obj):
        return rol_de(obj)


class RegistroUsuarioSerializer(serializers.Serializer):
    """El rol NO es un campo de entrada: todo registro público es 'paciente' (anti escalada de privilegios)."""
    nombre = serializers.CharField(min_length=2, max_length=100)
    email = serializers.EmailField(max_length=150)
    password = serializers.CharField(write_only=True, min_length=8, max_length=128,
                                     style={'input_type': 'password'})

    def validate_nombre(self, value):
        return limpiar_texto(value)

    def validate_email(self, value):
        value = value.strip().lower()
        if User.objects.filter(username__iexact=value).exists():
            raise serializers.ValidationError('Este correo ya está registrado.')
        return value

    def validate(self, attrs):
        usuario_tmp = User(username=attrs['email'], email=attrs['email'], first_name=attrs['nombre'])
        try:
            validate_password(attrs['password'], user=usuario_tmp)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({'password': list(exc.messages)})
        return attrs

    def create(self, validated_data):
        try:
            return User.objects.create_user(
                username=validated_data['email'], email=validated_data['email'],
                password=validated_data['password'], first_name=validated_data['nombre'],
            )
        except IntegrityError:  # carrera entre dos registros simultáneos
            raise serializers.ValidationError({'email': ['Este correo ya está registrado.']})


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField(write_only=True)
    password = serializers.CharField(write_only=True, style={'input_type': 'password'})

    def validate(self, attrs):
        user = authenticate(request=self.context.get('request'),
                            username=attrs['email'].strip().lower(), password=attrs['password'])
        if user is None or not user.is_active:
            # Mismo mensaje para "no existe" y "clave incorrecta": evita enumerar usuarios.
            raise CredencialesIncorrectas()
        attrs['user'] = user
        return attrs


# ---------------------------------------------------------------- Medicamentos
class MedicamentoSerializer(serializers.ModelSerializer):
    nombre = serializers.CharField(min_length=2, max_length=100)
    unidadPastilla = serializers.CharField(max_length=100)
    # La patologia llega como TEXTO ("Hipertensión") y se guarda en el catálogo Patologia.
    patologia = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=80)
    horas = serializers.ListField(child=serializers.CharField(), required=False, allow_empty=False)
    horasConfirmadasHoy = serializers.SerializerMethodField()

    class Meta:
        model = Medicamento
        fields = ('id', 'usuario', 'patologia', 'nombre', 'unidadPastilla', 'horaProgramada', 'horas', 'horarioSemanal',
                  'periodicidad', 'fechaFin', 'proximoControl', 'activo', 'confirmadaHoy', 'horasConfirmadasHoy',
                  'fechaUltimaConfirmacion')
        # El dueño y la confirmación diaria NO se aceptan desde el cliente (mass assignment).
        read_only_fields = ('id', 'usuario', 'confirmadaHoy', 'fechaUltimaConfirmacion')
        extra_kwargs = {'horaProgramada': {'required': False}}

    def get_horasConfirmadasHoy(self, obj):
        return sorted(horas_confirmadas(obj))

    def validate_horas(self, value):
        if len(value) > MAX_TOMAS_POR_DIA:
            raise serializers.ValidationError(f'Máximo {MAX_TOMAS_POR_DIA} tomas por día.')
        limpias = []
        for h in value:
            h = str(h).strip()
            if not HORA_RE.match(h):
                raise serializers.ValidationError(f'Hora inválida: "{h}". Usa el formato HH:MM (ej.: 14:30).')
            limpias.append(h)
        if len(set(limpias)) != len(limpias):
            raise serializers.ValidationError('Las horas de toma no pueden repetirse.')
        return sorted(limpias)

    def validate_fechaFin(self, value):
        sin_cambios = self.instance is not None and self.instance.fechaFin == value
        if value and value < timezone.localdate() and not sin_cambios:
            raise serializers.ValidationError('La fecha de término no puede estar en el pasado.')
        return value

    def _proteger_tratamiento_en_curso(self, attrs):
        """Un paciente no puede cerrar un tratamiento en curso desactivándolo ni acortando su duración."""
        inst, request = self.instance, self.context.get('request')
        if inst is None or request is None or es_admin(request.user) or not vigente(inst):
            return
        if attrs.get('activo') is False:
            raise serializers.ValidationError({'activo': ['No puedes desactivar un tratamiento en curso. Podrás eliminarlo cuando termine.']})
        nueva = attrs.get('fechaFin', inst.fechaFin)
        if inst.fechaFin and nueva and nueva < inst.fechaFin:
            raise serializers.ValidationError({'fechaFin': ['No puedes acortar un tratamiento en curso.']})

    def validate(self, attrs):
        attrs = super().validate(attrs)
        self._proteger_tratamiento_en_curso(attrs)
        horas, hora = attrs.get('horas'), attrs.get('horaProgramada')
        if horas:
            attrs['horaProgramada'] = datetime.time(*map(int, horas[0].split(':')))   # la primera hora
        elif hora is not None:
            attrs['horas'] = [hora.strftime('%H:%M')]
        elif self.instance is None:
            raise serializers.ValidationError({'horas': ['Indica al menos una hora de toma.']})
        return attrs

    def validate_nombre(self, value):
        return limpiar_texto(value)

    def validate_unidadPastilla(self, value):
        return limpiar_texto(value)

    def validate_patologia(self, value):
        """Texto -> objeto del catálogo (se crea si no existe). Vacío = sin patología."""
        if not value:
            return None
        nombre = limpiar_texto(value)
        existente = Patologia.objects.filter(nombre__iexact=nombre).first()
        return existente or Patologia.objects.create(nombre=nombre[:80])

    def validate_periodicidad(self, value):
        return limpiar_texto(value)

    def validate_horarioSemanal(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError('Debe ser un objeto con los 7 días de la semana.')
        faltan = [d for d in DIAS if d not in value]
        sobran = [k for k in value if k not in DIAS]
        if faltan or sobran:
            raise serializers.ValidationError(
                f'Claves inválidas. Faltan: {faltan or "ninguna"}. No permitidas: {sobran or "ninguna"}.')
        unidad = self.initial_data.get('unidadPastilla') if 'unidadPastilla' in getattr(self, 'initial_data', {}) else getattr(self.instance, 'unidadPastilla', '')
        maximo = maximo_dosis(unidad)
        etiqueta = str(unidad).strip().lower() if maximo != DOSIS_MAXIMA or str(unidad).strip().lower() in UNIDADES_DOSIS else 'comprimidos'
        limpio = {}
        for dia in DIAS:
            try:
                limpio[dia] = validar_dosis(value[dia], maximo, etiqueta)
            except serializers.ValidationError as exc:
                raise serializers.ValidationError({dia: exc.detail})
        if not any(limpio.values()):
            raise serializers.ValidationError('Debe indicar la dosis de al menos un día.')
        return limpio

    def validate_proximoControl(self, value):
        sin_cambios = self.instance is not None and self.instance.proximoControl == value
        if value and value < timezone.localdate() and not sin_cambios:
            raise serializers.ValidationError('La fecha del próximo control no puede estar en el pasado.')
        return value

    def to_representation(self, instance):
        datos = super().to_representation(instance)
        # "Confirmada hoy" solo es verdad si la última confirmación fue hoy.
        horas = instance.horas_del_dia()
        datos['horas'] = horas
        datos['confirmadaHoy'] = set(horas) <= horas_confirmadas(instance)
        datos['patologia'] = instance.patologia.nombre if instance.patologia else ''
        return datos


# ---------------------------------------------------------------- Tomas
class RegistroTomaSerializer(serializers.ModelSerializer):
    medicamentoNombre = serializers.CharField(source='medicamento.nombre', read_only=True)
    medicamentoUnidad = serializers.CharField(source='medicamento.unidadPastilla', read_only=True)

    class Meta:
        model = RegistroToma
        fields = ('id', 'medicamento', 'medicamentoNombre', 'medicamentoUnidad', 'fechaHora', 'horaProgramada', 'estado', 'dosis', 'notas')
        read_only_fields = ('id',)

    def validate_medicamento(self, value):
        user = self.context['request'].user
        if not (es_admin(user) or value.usuario_id == user.pk):
            # Mismo mensaje que "no existe": no revela medicamentos ajenos.
            raise serializers.ValidationError('El medicamento no existe o no te pertenece.')
        return value

    def validate_fechaHora(self, value):
        if value > timezone.now() + timedelta(minutes=5):
            raise serializers.ValidationError('La fecha y hora de la toma no puede estar en el futuro.')
        return value

    def validate_dosis(self, value):
        return validar_dosis(value)

    def validate_notas(self, value):
        return limpiar_texto(value)


# ---------------------------------------------------------------- Ficha crítica
TELEFONO_RE = re.compile(r'^\+?[0-9 ]{8,15}$')


def lista_de_textos(valor, maximo_items=20, maximo_largo=60):
    """Valida una lista de textos cortos (alergias, condiciones) y la sanitiza."""
    if not isinstance(valor, list):
        raise serializers.ValidationError('Debe ser una lista de textos.')
    if len(valor) > maximo_items:
        raise serializers.ValidationError(f'Máximo {maximo_items} elementos.')
    limpia = []
    for item in valor:
        if not isinstance(item, str):
            raise serializers.ValidationError('Cada elemento debe ser un texto.')
        texto = limpiar_texto(item)
        if len(texto) > maximo_largo:
            raise serializers.ValidationError(f'Cada elemento admite hasta {maximo_largo} caracteres.')
        if texto:
            limpia.append(texto)
    return limpia


class FichaCriticaSerializer(serializers.ModelSerializer):
    class Meta:
        model = FichaCritica
        fields = ('grupoSanguineo', 'alergias', 'condiciones', 'contactoNombre', 'contactoTelefono', 'actualizado')
        read_only_fields = ('actualizado',)

    def validate_alergias(self, value):
        return lista_de_textos(value)

    def validate_condiciones(self, value):
        return lista_de_textos(value)

    def validate_contactoNombre(self, value):
        return limpiar_texto(value)

    def validate_contactoTelefono(self, value):
        value = value.strip()
        if value and not TELEFONO_RE.match(value):
            raise serializers.ValidationError('Teléfono inválido. Ejemplo: +56 9 1234 5678.')
        return value


# ---------------------------------------------------------------- Pánico
class EventoPanicoSerializer(serializers.ModelSerializer):
    """Vista del paciente: su propio incidente completo."""
    numeroEmergencia = serializers.SerializerMethodField()

    class Meta:
        model = EventoPanico
        fields = ('id', 'estado', 'fechaActivacion', 'fechaCierre', 'sintomaReportado',
                  'snapshotMedicacion', 'salaUrl', 'numeroEmergencia')
        read_only_fields = fields

    def get_numeroEmergencia(self, obj):
        return NUMERO_EMERGENCIA


class EventoPanicoResumenSerializer(serializers.ModelSerializer):
    """Lista del profesional: lo mínimo para priorizar (sin medicación ni ficha)."""
    paciente = serializers.CharField(source='usuario.first_name', read_only=True)

    class Meta:
        model = EventoPanico
        fields = ('id', 'paciente', 'estado', 'fechaActivacion', 'sintomaReportado')
        read_only_fields = fields


class SintomaSerializer(serializers.Serializer):
    sintomaReportado = serializers.CharField(required=False, allow_blank=True, max_length=255, default='')

    def validate_sintomaReportado(self, value):
        return limpiar_texto(value)
