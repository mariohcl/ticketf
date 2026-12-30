# orders/services/correo.py
import logging

from django.conf import settings
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse

logger = logging.getLogger(__name__)


def enviar_confirmacion(orden, request=None) -> bool:
    """
    Envía el enlace para ver y descargar los tickets.
    Un correo que falla no puede botar una compra ya pagada: se registra y se sigue.
    """
    ruta = reverse("orders:public-checkout-success", kwargs={"codigo": orden.codigo})
    enlace = request.build_absolute_uri(ruta) if request else settings.SITIO_URL + ruta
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
