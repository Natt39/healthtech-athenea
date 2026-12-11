"""Lógica de las tomas del día (varias por día), separada de las vistas para poder probarla sola."""
import re

from django.utils import timezone

HORA_RE = re.compile(r'^([01]\d|2[0-3]):[0-5]\d$')
MAX_TOMAS_POR_DIA = 6


def tomas_de_hoy(medicamento, hoy=None):
    """Tomas «tomadas» hoy. Usa el prefetch `tomas_hoy` si la vista lo cargó (evita una consulta por fila)."""
    hoy = hoy or timezone.localdate()
    filas = getattr(medicamento, 'tomas_hoy', None)
    if filas is None:
        filas = list(medicamento.tomas.filter(estado='tomada', fechaHora__date=hoy))
    return filas


def horas_confirmadas(medicamento, hoy=None):
    """Conjunto de horas ('HH:MM') ya confirmadas hoy."""
    filas = tomas_de_hoy(medicamento, hoy)
    horas = {f.horaProgramada.strftime('%H:%M') for f in filas if f.horaProgramada}
    if any(f.horaProgramada is None for f in filas):          # tomas antiguas, sin hora asociada
        horas.add(medicamento.horas_del_dia()[0])
    return horas


def vigente(medicamento, hoy=None):
    """Activo y dentro de su duración (fechaFin)."""
    hoy = hoy or timezone.localdate()
    return medicamento.activo and (medicamento.fechaFin is None or medicamento.fechaFin >= hoy)
