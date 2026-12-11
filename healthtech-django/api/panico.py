"""Lógica del botón de pánico, separada de las vistas para poder probarla sola."""
import secrets

from django.utils import timezone
from datetime import timedelta

from .horarios import vigente
from .models import AuditoriaAcceso, EventoPanico, RegistroToma

NUMERO_EMERGENCIA = '131'   # SAMU (Chile)
DIAS = ('lunes', 'martes', 'miercoles', 'jueves', 'viernes', 'sabado', 'domingo')


def crear_sala():
    """URL de videollamada con nombre aleatorio e impredecible; sin datos personales (OWASP A04)."""
    return f'https://meet.jit.si/HealthTechAthenea-{secrets.token_urlsafe(9)}'


def foto_fija_medicacion(usuario):
    """Medicación activa + tomas de las últimas 24 h, congeladas en un diccionario (JSON)."""
    ahora = timezone.now()
    dia = DIAS[timezone.localdate().weekday()]
    medicamentos = []
    for m in usuario.medicamentos.filter(activo=True).select_related('patologia'):
        if not vigente(m):                      # tratamientos ya terminados no se informan como activos
            continue
        medicamentos.append({
            'nombre': m.nombre, 'unidad': m.unidadPastilla, 'hora': m.horaProgramada.strftime('%H:%M'),
            'horas': m.horas_del_dia(),
            'patologia': m.patologia.nombre if m.patologia else '',
            'dosisHoy': (m.horarioSemanal or {}).get(dia, ''),
        })
    tomas = (RegistroToma.objects.filter(medicamento__usuario=usuario, fechaHora__gte=ahora - timedelta(hours=24))
             .select_related('medicamento').order_by('-fechaHora'))
    return {
        'generado': ahora.isoformat(),
        'medicamentos': medicamentos,
        'tomasUltimas24h': [{'medicamento': t.medicamento.nombre, 'estado': t.estado, 'dosis': t.dosis,
                             'fechaHora': t.fechaHora.isoformat()} for t in tomas],
    }


def activar_panico(usuario, sintoma=''):
    """Crea el incidente. Idempotente: si ya hay uno abierto, devuelve ese (evita duplicados)."""
    abierto = usuario.eventos_panico.filter(estado=EventoPanico.Estado.ABIERTO).first()
    if abierto:
        return abierto, False
    evento = EventoPanico.objects.create(usuario=usuario, sintomaReportado=sintoma,
                                         snapshotMedicacion=foto_fija_medicacion(usuario), salaUrl=crear_sala())
    registrar(usuario, usuario, 'activar_panico', f'evento:{evento.pk}')
    return evento, True


def registrar(actor, paciente, accion, recurso=''):
    AuditoriaAcceso.objects.create(actor=actor, paciente=paciente, accion=accion, recurso=recurso)
