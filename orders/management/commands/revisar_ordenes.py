import logging
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.webpay import wb
from orders.models import Orden
from orders.services.avisos import enviar_pendientes
from orders.services.correo import MAX_INTENTOS, enviar_confirmacion
from orders.services.cupos import MINUTOS_GRACIA
from orders.services.pagos import resolver_pago

logger = logging.getLogger(__name__)

# Webpay permite consultar el estado de un pago durante 7 días
DIAS_CONSULTA = 7


class Command(BaseCommand):
    help = (
        "Revisa en Webpay las órdenes que quedaron pendientes: entrega las pagadas, vence las demás "
        "y reintenta los correos que fallaron. "
        "Conviene programarlo cada 10 minutos."
    )

    def handle(self, *args, **options):
        ahora = timezone.now()
        pendientes = Orden.objects.select_related("evento").filter(
            estado="pendiente"
        ).exclude(reserva_hasta__gt=ahora - timedelta(minutes=MINUTOS_GRACIA))
        pagadas = vencidas = sin_respuesta = 0

        for orden in pendientes:
            tx = {}
            if orden.webpay_token:
                try:
                    tx = wb().status(orden.webpay_token)
                except Exception as e:
                    # Sin respuesta no se puede afirmar que no pagó: se reintenta después
                    if orden.created_at > ahora - timedelta(days=DIAS_CONSULTA):
                        logger.warning("Webpay no respondió por la orden %s (%s)", orden.id, type(e).__name__)
                        sin_respuesta += 1
                        continue

            if tx.get("status") == "AUTHORIZED":
                resultado = resolver_pago(orden, tx)
                pagadas += resultado == "pagada"
                sin_respuesta += resultado == "no_coincide"
            else:
                vencidas += Orden.objects.filter(pk=orden.pk, estado="pendiente").update(estado="vencida")

        correos = 0
        for orden in Orden.objects.select_related("evento").filter(
            estado="pagada", correo_estado="pendiente", correo_intentos__lt=MAX_INTENTOS
        )[:50]:
            correos += enviar_confirmacion(orden)

        correos += enviar_pendientes()

        # Reservas que nunca llegaron a dar un correo ni a pagar
        Orden.objects.filter(
            comprador_email="", webpay_token=None, estado__in=["vencida", "anulada"],
            created_at__lt=ahora - timedelta(days=1),
        ).delete()

        self.stdout.write(
            f"Pagadas: {pagadas}. Vencidas: {vencidas}. Por revisar: {sin_respuesta}. Correos: {correos}."
        )
