import logging
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.webpay import wb
from orders.models import Orden
from orders.services.checkout import (
    MINUTOS_RESERVA_CODIGO, corresponde, datos_de_pago, esta_autorizado, finalizar_pago_y_generar_codigo,
)
from orders.services.correo import enviar_confirmacion

logger = logging.getLogger(__name__)

# Webpay permite consultar el estado de un pago durante 7 días
DIAS_CONSULTA = 7


class Command(BaseCommand):
    help = (
        "Revisa en Webpay las órdenes que quedaron pendientes: entrega las pagadas y vence las demás. "
        "Conviene programarlo cada 10 minutos."
    )

    def handle(self, *args, **options):
        ahora = timezone.now()
        pendientes = Orden.objects.select_related("evento").filter(
            estado="pendiente", created_at__lt=ahora - timedelta(minutes=MINUTOS_RESERVA_CODIGO)
        )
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

            if esta_autorizado(tx):
                if not corresponde(tx, orden):
                    logger.error("El pago de la orden %s no coincide con lo cobrado", orden.id)
                    sin_respuesta += 1
                    continue
                if finalizar_pago_y_generar_codigo(orden, medio_pago="webpay", datos_pago=datos_de_pago(tx)):
                    enviar_confirmacion(orden)
                    pagadas += 1
            else:
                vencidas += Orden.objects.filter(pk=orden.pk, estado="pendiente").update(estado="vencida")

        self.stdout.write(f"Pagadas: {pagadas}. Vencidas: {vencidas}. Por revisar: {sin_respuesta}.")
