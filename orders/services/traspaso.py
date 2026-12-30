# orders/services/traspaso.py
from django.db import transaction

from orders.models import Ticket, TicketActionLog


@transaction.atomic
def reemplazar(ticket, *, accion, motivo, usuario=None, **cambios):
    """
    Anula un ticket y emite otro en su lugar. El código anterior deja de servir en el acto.
    Devuelve None si ya no estaba vigente, por ejemplo porque recién se usó.
    """
    anulado = Ticket.objects.filter(pk=ticket.pk, estado="disponible").update(estado="anulado")
    if not anulado:
        return None
    datos = {
        "asistente_email": ticket.asistente_email, "asistente_nombre": ticket.asistente_nombre,
        "traspasado": ticket.traspasado, **cambios,
    }
    nuevo = Ticket.objects.create(
        orden=ticket.orden, evento=ticket.evento, tipo=ticket.tipo, etapa=ticket.etapa, precio=ticket.precio, **datos
    )
    Ticket.objects.filter(pk=ticket.pk).update(replaced_by=nuevo)
    TicketActionLog.objects.create(ticket=ticket, action="anular", reason=motivo, performed_by=usuario)
    TicketActionLog.objects.create(
        ticket=nuevo, action=accion, reason=f"Reemplaza al #{ticket.id}", performed_by=usuario
    )
    return nuevo


def traspasar(ticket, *, nombre, email):
    return reemplazar(
        ticket, accion="traspasar", motivo="Traspaso",
        asistente_nombre=nombre, asistente_email=email.lower(), traspasado=True,
    )
