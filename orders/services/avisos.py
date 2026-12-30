# orders/services/avisos.py
import logging

from django.core.mail import EmailMessage
from django.db import transaction
from django.db.models import F

from orders.models import AvisoEnvio, AvisoEvento, Ticket

logger = logging.getLogger(__name__)

MAX_INTENTOS = 5


@transaction.atomic
def crear_aviso(evento, asunto, mensaje, usuario=None):
    """Deja un correo por persona en la fila: quien compró y quien recibió un traspaso."""
    aviso = AvisoEvento.objects.create(
        evento=evento, asunto=" ".join(asunto.split())[:150], mensaje=mensaje, creado_por=usuario
    )
    correos = set()
    for comprador, asistente in Ticket.objects.filter(evento=evento, orden__estado="pagada").exclude(
        estado="anulado"
    ).values_list("orden__comprador_email", "asistente_email"):
        correos |= {comprador.lower(), asistente.lower()}
    AvisoEnvio.objects.bulk_create([
        AvisoEnvio(aviso=aviso, email=c) for c in sorted(correos) if c and not c.endswith("@anonimo.invalid")
    ])
    return aviso


def enviar_pendientes(maximo=100) -> int:
    enviados = 0
    pendientes = AvisoEnvio.objects.filter(estado="pendiente").select_related("aviso").order_by("id")[:maximo]
    for e in list(pendientes):
        # Lo toma antes de enviarlo: si dos procesos coinciden, sale un solo correo
        if not AvisoEnvio.objects.filter(pk=e.pk, estado="pendiente").update(estado="enviado", intentos=F("intentos") + 1):
            continue
        try:
            EmailMessage(e.aviso.asunto, e.aviso.mensaje, to=[e.email]).send()
            enviados += 1
        except Exception:
            logger.exception("No se pudo enviar el aviso %s", e.pk)
            AvisoEnvio.objects.filter(pk=e.pk).update(
                estado="error" if e.intentos + 1 >= MAX_INTENTOS else "pendiente"
            )
    return enviados
