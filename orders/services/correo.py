# orders/services/correo.py
import logging

from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse

logger = logging.getLogger(__name__)


def enviar_confirmacion(request, orden) -> bool:
    """
    Envía el enlace para ver y descargar los tickets.
    Un correo que falla no puede botar una compra ya pagada: se registra y se sigue.
    """
    enlace = request.build_absolute_uri(
        reverse("orders:public-checkout-success", kwargs={"codigo": orden.codigo})
    )
    try:
        send_mail(
            f"Tus tickets para {' '.join(orden.evento.nombre.split())}",
            render_to_string("orders/email_confirmacion.txt", {"orden": orden, "enlace": enlace}),
            None,
            [orden.comprador_email],
        )
    except Exception:
        logger.exception("No se pudo enviar la confirmación de la orden %s", orden.id)
        return False
    return True
