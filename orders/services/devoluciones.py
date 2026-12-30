# orders/services/devoluciones.py
import logging

from django.db import transaction
from django.db.models import Sum
from transbank.error.transbank_error import TransbankError

from core.webpay import wb
from orders.models import Devolucion, Orden, SharedPurchaseCode, Ticket, TicketActionLog

logger = logging.getLogger(__name__)


class DevolucionError(ValueError):
    """No se puede devolver. El mensaje se le muestra al organizador."""


def monto_devuelto(orden) -> int:
    """Incluye las que están por revisar: ese dinero pudo haber salido."""
    return orden.devoluciones.exclude(estado="fallida").aggregate(n=Sum("monto"))["n"] or 0


def calcular_monto(orden, tickets) -> int:
    """
    Lo que pagó por esos tickets, con su parte del descuento.
    El último en devolverse se lleva lo que quede, para que los redondeos cuadren.
    """
    disponible = orden.total - monto_devuelto(orden)
    quedan = orden.tickets.exclude(estado="anulado").exclude(pk__in=[t.pk for t in tickets])
    if not quedan.exists():
        return disponible
    if not orden.subtotal:
        return 0
    return min(disponible, sum(t.precio for t in tickets) * orden.total // orden.subtotal)


def _pedir_a_webpay(devolucion):
    """Deja la devolución en su estado final, o por revisar si no se sabe qué pasó."""
    orden = devolucion.orden
    if not devolucion.monto or orden.medio_pago != "webpay":
        devolucion.estado = "hecha"
        devolucion.detalle = "" if not devolucion.monto else "Fuera de Webpay: el dinero lo entrega la productora"
    else:
        try:
            r = wb().refund(orden.webpay_token, devolucion.monto)
            if r.get("type") == "REVERSED" or (r.get("type") == "NULLIFIED" and r.get("response_code") == 0):
                devolucion.estado = "hecha"
                # REVERSED: se anuló el mismo cobro. NULLIFIED: es un abono aparte, con su propio código
                devolucion.detalle = (
                    "Webpay anuló el cobro" if r.get("type") == "REVERSED"
                    else f"Webpay abonó el dinero, código {r.get('authorization_code') or 'sin informar'}"
                )
            else:
                devolucion.estado = "fallida"
                devolucion.detalle = f"Webpay respondió {r.get('response_code')}"
        except TransbankError as e:
            # Transbank contestó que no: no salió dinero
            devolucion.estado, devolucion.detalle = "fallida", str(e)[:255]
        except Exception as e:
            logger.exception("No se sabe si se devolvió la orden %s", orden.id)
            devolucion.detalle = f"Sin respuesta de Webpay ({type(e).__name__}). Revísalo en el portal de Transbank."
    devolucion.save(update_fields=["estado", "detalle"])


@transaction.atomic
def cerrar(devolucion):
    """El dinero ya salió: anula los tickets, libera el cupo y actualiza la orden."""
    orden = Orden.objects.select_for_update().get(pk=devolucion.orden_id)
    for t in devolucion.tickets.exclude(estado="anulado"):
        Ticket.objects.filter(pk=t.pk).update(estado="anulado")
        TicketActionLog.objects.create(
            ticket=t, action="devolver", reason=devolucion.motivo, performed_by=devolucion.creada_por
        )
    if orden.estado == "pagada" and not orden.tickets.exclude(estado="anulado").exists():
        Orden.objects.filter(pk=orden.pk).update(estado="devuelta")
        SharedPurchaseCode.objects.filter(orden=orden).update(active=False)


def devolver(orden, tickets, motivo, usuario=None):
    """Devuelve una o más entradas de una orden pagada."""
    with transaction.atomic():
        orden = Orden.objects.select_for_update().get(pk=orden.pk)
        tickets = list(Ticket.objects.select_for_update().filter(orden=orden, pk__in=[t.pk for t in tickets]))
        if orden.estado != "pagada" or not tickets:
            raise DevolucionError("No hay nada que devolver en esta orden.")
        if any(t.estado != "disponible" for t in tickets):
            raise DevolucionError("Solo se devuelven entradas vigentes que no se han usado.")
        if orden.devoluciones.filter(estado="por_revisar", tickets__in=tickets).exists():
            raise DevolucionError("Esas entradas tienen una devolución por revisar.")
        devolucion = Devolucion.objects.create(
            orden=orden, monto=calcular_monto(orden, tickets), motivo=motivo, creada_por=usuario
        )
        devolucion.tickets.set(tickets)

    # Fuera de la transacción: si algo falla después, queda el registro de que se pidió
    _pedir_a_webpay(devolucion)
    if devolucion.estado == "hecha":
        cerrar(devolucion)
    return devolucion


def devolver_sin_cupo(orden, datos_pago):
    """Se pagó cuando ya no quedaban entradas: el dinero vuelve completo y de inmediato."""
    tomada = Orden.objects.filter(pk=orden.pk).exclude(estado__in=["pagada", "devuelta"]).update(
        estado="devuelta", medio_pago="webpay", **datos_pago
    )
    if not tomada:
        return None
    orden.refresh_from_db()
    devolucion = Devolucion.objects.create(
        orden=orden, monto=orden.total, motivo="Se pagó cuando ya no quedaban entradas"
    )
    _pedir_a_webpay(devolucion)
    return devolucion
