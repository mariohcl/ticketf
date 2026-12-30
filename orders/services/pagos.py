# orders/services/pagos.py
import logging

from orders.models import Orden
from .checkout import SinCupo, corresponde, datos_de_pago, esta_autorizado, finalizar_pago_y_generar_codigo
from .correo import enviar_confirmacion
from .devoluciones import devolver_sin_cupo

logger = logging.getLogger(__name__)


def resolver_pago(orden, tx, request=None) -> str:
    """
    Aplica a la orden lo que respondió Webpay. Lo usan el retorno del comprador y la
    revisión de pendientes. Devuelve: pagada, rechazada, no_coincide o sin_cupo.
    """
    if not esta_autorizado(tx):
        Orden.objects.filter(pk=orden.pk).exclude(estado__in=["pagada", "devuelta"]).update(estado="rechazada")
        return "rechazada"

    if not corresponde(tx, orden):
        logger.error("El pago de la orden %s no coincide con lo cobrado", orden.id)
        return "no_coincide"

    try:
        nueva = finalizar_pago_y_generar_codigo(orden, medio_pago="webpay", datos_pago=datos_de_pago(tx))
    except SinCupo:
        devolver_sin_cupo(orden, datos_de_pago(tx))
        return "sin_cupo"
    if nueva:
        enviar_confirmacion(orden, request)
    return "pagada"
