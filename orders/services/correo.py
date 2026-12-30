# orders/services/correo.py
import logging

from django.conf import settings
from django.core.mail import EmailMessage
from django.db.models import F, Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from orders.models import Orden, Ticket
from .pdf import pdf_de_tickets

logger = logging.getLogger(__name__)

MAX_INTENTOS = 5


def enlace_absoluto(nombre, request=None, **kwargs):
    ruta = reverse(nombre, kwargs=kwargs)
    return request.build_absolute_uri(ruta) if request else settings.SITIO_URL + ruta


def _asunto(texto):
    return " ".join(texto.split())


def enviar_confirmacion(orden, request=None) -> bool:
    """
    Envía el resumen de la compra con los tickets en PDF.
    Un correo que falla no puede botar una compra ya pagada: queda pendiente, se
    reintenta con el comando revisar_ordenes y el organizador lo ve en la orden.
    """
    tickets = list(
        orden.tickets.exclude(estado="anulado").filter(traspasado=False).select_related("tipo", "evento")
    )
    try:
        correo = EmailMessage(
            _asunto(f"Tus tickets para {orden.evento.nombre}"),
            render_to_string("orders/email_confirmacion.txt", {
                "orden": orden, "items": orden.items.select_related("tipo", "etapa"),
                "enlace": enlace_absoluto("orders:public-checkout-success", request, codigo=orden.codigo),
            }),
            to=[orden.comprador_email],
        )
        correo.attach(f"tickets-orden-{orden.id}.pdf", pdf_de_tickets(tickets), "application/pdf")
        correo.send()
    except Exception:
        logger.exception("No se pudo enviar la confirmación de la orden %s", orden.id)
        intentos = orden.correo_intentos + 1
        Orden.objects.filter(pk=orden.pk).update(
            correo_intentos=F("correo_intentos") + 1,
            correo_estado="error" if intentos >= MAX_INTENTOS else "pendiente",
        )
        return False
    Orden.objects.filter(pk=orden.pk).update(correo_estado="enviado")
    return True


def enviar_ticket(ticket, plantilla, asunto, request=None, **contexto) -> bool:
    """Envía una sola entrada a quien la tiene ahora."""
    try:
        correo = EmailMessage(
            _asunto(asunto),
            render_to_string(plantilla, {
                "ticket": ticket, "enlace": enlace_absoluto("orders:public-ticket", request, code=ticket.code), **contexto,
            }),
            to=[ticket.asistente_email],
        )
        correo.attach(f"ticket-{ticket.id}.pdf", pdf_de_tickets([ticket]), "application/pdf")
        correo.send()
    except Exception:
        logger.exception("No se pudo enviar el ticket %s", ticket.id)
        return False
    return True


def enviar_recuperacion(email, request=None) -> bool:
    """Los enlaces de las compras y entradas vigentes de un correo. No envía nada si no hay."""
    hoy = timezone.localdate()
    vigente = Q(evento__fecha_termino__gte=hoy) | Q(evento__fecha_termino=None, evento__fecha_inicio__gte=hoy) | Q(
        evento__fecha_termino=None, evento__fecha_inicio=None
    )
    enlaces = [
        (f"{o.evento.nombre}, orden #{o.id}",
         enlace_absoluto("orders:public-checkout-success", request, codigo=o.codigo))
        for o in Orden.objects.filter(vigente, comprador_email__iexact=email, estado="pagada").select_related("evento")
    ] + [
        (f"{t.evento.nombre}, {t.tipo.nombre}", enlace_absoluto("orders:public-ticket", request, code=t.code))
        for t in Ticket.objects.filter(
            vigente, asistente_email__iexact=email, traspasado=True, orden__estado="pagada"
        ).exclude(estado="anulado").select_related("evento", "tipo")
    ]
    if not enlaces:
        return False
    try:
        EmailMessage(
            "Tus entradas en Ticket-F", render_to_string("orders/email_recuperar.txt", {"enlaces": enlaces}), to=[email]
        ).send()
    except Exception:
        logger.exception("No se pudo enviar la recuperación de entradas")
        return False
    return True
