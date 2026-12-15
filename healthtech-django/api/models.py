from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone


class PerfilUsuario(models.Model):
    """Perfil 1-a-1 con User: guarda el rol usado para el control de acceso."""

    class Rol(models.TextChoices):
        PACIENTE = 'paciente', 'Paciente'
        MEDICO = 'medico', 'Médico'
        ENFERMERIA = 'enfermero', 'Enfermería'

    usuario = models.OneToOneField(User, on_delete=models.CASCADE, related_name='perfil')
    rol = models.CharField(max_length=20, choices=Rol.choices, default=Rol.PACIENTE)
    creado = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.usuario.username} ({self.rol})'


class Patologia(models.Model):
    """Catálogo de patologías: evita escribir 'Hipertensión' de cinco maneras distintas (3FN)."""
    nombre = models.CharField(max_length=80, unique=True)

    class Meta:
        ordering = ['nombre']

    def __str__(self):
        return self.nombre


class Medicamento(models.Model):
    """Un tratamiento del paciente (en el informe: tabla «tratamientos»)."""
    usuario = models.ForeignKey(User, on_delete=models.CASCADE, related_name='medicamentos')
    patologia = models.ForeignKey(Patologia, null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name='medicamentos')
    nombre = models.CharField(max_length=100)
    unidadPastilla = models.CharField(max_length=100)
    horaProgramada = models.TimeField()
    # Ej.: {"lunes": "1", "martes": "1/2", ..., "domingo": ""}  (JSON: el esquema semanal varía)
    horarioSemanal = models.JSONField()
    # Todas las horas de toma del día (1 a 6), ej.: ["08:00", "14:00", "20:00"]. horaProgramada = la primera.
    horas = models.JSONField(default=list, blank=True)
    periodicidad = models.CharField(max_length=50, default='semanal')
    fechaFin = models.DateField(null=True, blank=True)   # tratamientos de corta duración (ej.: 7 días)
    proximoControl = models.DateField(null=True, blank=True)
    activo = models.BooleanField(default=True)
    confirmadaHoy = models.BooleanField(default=False)
    fechaUltimaConfirmacion = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ['nombre', 'id']
        # Índice para la consulta más frecuente: «mis tratamientos activos».
        indexes = [models.Index(fields=['usuario', 'activo'], name='med_usuario_activo_idx')]

    def __str__(self):
        return self.nombre

    @property
    def propietario(self):
        return self.usuario

    def horas_del_dia(self):
        return list(self.horas) if self.horas else [self.horaProgramada.strftime('%H:%M')]


class RegistroToma(models.Model):
    """Cada vez que el paciente toma (u omite) un medicamento."""

    class Estado(models.TextChoices):
        TOMADA = 'tomada', 'Tomada'
        OMITIDA = 'omitida', 'Omitida'

    medicamento = models.ForeignKey(Medicamento, on_delete=models.CASCADE, related_name='tomas')
    fechaHora = models.DateTimeField(default=timezone.now)
    horaProgramada = models.TimeField(null=True, blank=True)   # a qué toma del día corresponde (ej.: 14:00)
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.TOMADA)
    dosis = models.CharField(max_length=20, blank=True, default='')
    notas = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        ordering = ['-fechaHora', '-id']
        indexes = [models.Index(fields=['medicamento', '-fechaHora'], name='toma_med_fecha_idx')]

    def __str__(self):
        return f'{self.medicamento.nombre} - {self.estado} ({self.fechaHora:%d-%m-%Y %H:%M})'

    @property
    def propietario(self):
        return self.medicamento.usuario


class FichaCritica(models.Model):
    """Datos que un profesional necesita ver en una emergencia (relación 1:1 con el usuario)."""

    class Grupo(models.TextChoices):
        A_POS = 'A+', 'A+'
        A_NEG = 'A-', 'A-'
        B_POS = 'B+', 'B+'
        B_NEG = 'B-', 'B-'
        AB_POS = 'AB+', 'AB+'
        AB_NEG = 'AB-', 'AB-'
        O_POS = 'O+', 'O+'
        O_NEG = 'O-', 'O-'

    usuario = models.OneToOneField(User, on_delete=models.CASCADE, related_name='ficha')
    grupoSanguineo = models.CharField(max_length=3, choices=Grupo.choices, blank=True, default='')
    alergias = models.JSONField(default=list, blank=True)       # lista de textos
    condiciones = models.JSONField(default=list, blank=True)    # patologías de base
    contactoNombre = models.CharField(max_length=100, blank=True, default='')
    contactoTelefono = models.CharField(max_length=20, blank=True, default='')
    actualizado = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'Ficha de {self.usuario.username}'

    @property
    def propietario(self):
        return self.usuario


class EventoPanico(models.Model):
    """Incidente de emergencia: guarda una «foto fija» de la medicación al momento de activarlo."""

    class Estado(models.TextChoices):
        ABIERTO = 'abierto', 'Abierto'
        CERRADO = 'cerrado', 'Cerrado'

    usuario = models.ForeignKey(User, on_delete=models.CASCADE, related_name='eventos_panico')
    fechaActivacion = models.DateTimeField(auto_now_add=True)
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.ABIERTO)
    sintomaReportado = models.CharField(max_length=255, blank=True, default='')
    snapshotMedicacion = models.JSONField(default=dict)
    salaUrl = models.URLField(max_length=200, blank=True, default='')
    fechaCierre = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-fechaActivacion', '-id']
        constraints = [
            # La base de datos garantiza UN solo incidente abierto por usuario
            # (aunque el botón se pulse dos veces a la vez).
            models.UniqueConstraint(fields=['usuario'], condition=models.Q(estado='abierto'),
                                    name='un_panico_abierto_por_usuario'),
        ]
        indexes = [models.Index(fields=['usuario', '-fechaActivacion'], name='panico_usuario_fecha_idx')]

    def __str__(self):
        return f'Pánico {self.pk} - {self.usuario.username} ({self.estado})'

    @property
    def propietario(self):
        return self.usuario


class AuditoriaAcceso(models.Model):
    """Bitácora de SOLO inserción: quién hizo qué sobre los datos de qué paciente."""
    actor = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name='auditorias_hechas')
    paciente = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name='auditorias_recibidas')
    accion = models.CharField(max_length=40)
    recurso = models.CharField(max_length=60, blank=True, default='')
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-timestamp', '-id']

    def save(self, *args, **kwargs):
        if self.pk:
            raise PermissionError('La auditoría es de solo inserción: no se puede modificar.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError('La auditoría es de solo inserción: no se puede borrar.')

    def __str__(self):
        return f'{self.timestamp:%d-%m-%Y %H:%M} {self.accion} ({self.recurso})'


class Cita(models.Model):
    """Cita de un paciente con un médico (alimenta la agenda de los próximos 3 días y las consultas pasadas)."""

    class Estado(models.TextChoices):
        PROGRAMADA = 'programada', 'Programada'
        REALIZADA = 'realizada', 'Realizada'
        CANCELADA = 'cancelada', 'Cancelada'

    paciente = models.ForeignKey(User, on_delete=models.CASCADE, related_name='citas')
    profesional = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name='citas_agendadas')
    fechaHora = models.DateTimeField()
    motivo = models.CharField(max_length=200)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.PROGRAMADA)
    notas = models.CharField(max_length=500, blank=True, default='')

    class Meta:
        ordering = ['fechaHora', 'id']
        indexes = [models.Index(fields=['profesional', 'fechaHora'], name='cita_prof_fecha_idx'),
                   models.Index(fields=['paciente', '-fechaHora'], name='cita_pac_fecha_idx')]

    def __str__(self):
        return f'Cita {self.paciente.username} {self.fechaHora:%d-%m-%Y %H:%M} ({self.estado})'
