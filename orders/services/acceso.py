# orders/services/acceso.py
"""Reglas de la puerta: qué día sirve un ticket y cuántas veces puede entrar."""
from datetime import timedelta

from django.db.models import F
from django.utils import timezone

from orders.models import Ticket

# Una fiesta que termina a las 3 AM sigue siendo del día anterior
HORA_CAMBIO_DE_DIA = 5


def dia_de_acceso(momento=None):
    """El día del evento al que corresponde un momento, en hora de Chile."""
    momento = timezone.localtime(momento or timezone.now())
    return (momento.replace(tzinfo=None) - timedelta(hours=HORA_CAMBIO_DE_DIA)).date()


def motivo_rechazo(ticket, hoy):
    """Devuelve el motivo por el que no puede entrar, o None si puede."""
    tipo, evento = ticket.tipo, ticket.evento

    if ticket.estado == "anulado":
        return "CANCELLED"
    if ticket.orden.estado != "pagada":
        return "ORDER_NOT_PAID"
    if evento.estado == "cancelado":
        return "EVENT_CANCELLED"

    # Fechas: el día propio del ticket, o si no tiene, las del evento
    un_dia = tipo.access_policy == "un_dia"
    if un_dia and tipo.valid_day:
        desde = hasta = tipo.valid_day
    else:
        desde, hasta = evento.fecha_inicio, evento.fecha_termino or evento.fecha_inicio
    if desde and hoy < desde:
        return "TOO_EARLY"
    if hasta and hoy > hasta:
        return "EXPIRED"

    if ticket.estado == "disponible":
        return None

    # Ya entró antes
    if un_dia and dia_de_acceso(ticket.used_at) != hoy:
        return "ALREADY_USED"
    if dia_de_acceso(ticket.ultimo_ingreso or ticket.used_at) == hoy and tipo.reentry_rule != "ilimitado":
        return "ALREADY_USED"
    return None


def registrar_ingreso(ticket):
    """
    Marca el ingreso si las reglas lo permiten. Devuelve el motivo de rechazo, o None.

    El UPDATE exige que nadie más haya registrado un ingreso desde que se leyó el
    ticket: si dos lectores escanean a la vez, el segundo vuelve a revisar las reglas.
    """
    for _ in range(5):
        ahora = timezone.now()
        motivo = motivo_rechazo(ticket, dia_de_acceso(ahora))
        if motivo:
            return motivo
        cambios = {"estado": "quemado", "ingresos": F("ingresos") + 1, "ultimo_ingreso": ahora}
        if ticket.estado == "disponible":
            cambios["used_at"] = ahora
        gano = Ticket.objects.filter(
            pk=ticket.pk, estado=ticket.estado, ingresos=ticket.ingresos
        ).update(**cambios)
        ticket.refresh_from_db()
        if gano:
            return None
    return "ALREADY_USED"
