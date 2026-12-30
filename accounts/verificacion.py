# accounts/verificacion.py
import logging

from django.core import signing
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse

logger = logging.getLogger(__name__)

SAL = "accounts.verificar-correo"
DIAS_VALIDEZ = 3


def enviar_verificacion(request, user) -> bool:
    token = signing.dumps({"id": user.pk, "email": user.email}, salt=SAL)
    enlace = request.build_absolute_uri(reverse("accounts:verificar_correo", args=[token]))
    try:
        send_mail(
            "Confirma tu correo en Ticket-F",
            render_to_string(
                "accounts/email_verificacion.txt",
                {"user": user, "enlace": enlace, "dias": DIAS_VALIDEZ},
            ),
            None,
            [user.email],
        )
    except Exception:
        logger.exception("No se pudo enviar la verificación al usuario %s", user.pk)
        return False
    return True


def token_corresponde(token, user) -> bool:
    try:
        datos = signing.loads(token, salt=SAL, max_age=DIAS_VALIDEZ * 24 * 60 * 60)
    except signing.BadSignature:
        return False
    return datos == {"id": user.pk, "email": user.email}
