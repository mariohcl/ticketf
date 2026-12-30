# orders/services/ventas.py
"""Las cifras de dinero de un evento, siempre a partir de lo que se cobró de verdad."""
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Count, Q, Sum

from orders.models import Orden, Ticket
from .cupos import Cupos


def liquidacion(evento) -> dict:
    """
    bruto - descuentos - devoluciones - comisión = neto

    Las devoluciones por revisar se restan: ese dinero pudo haber salido.
    La comisión se calcula por orden, sobre lo que quedó pagado.
    """
    ordenes = Orden.objects.filter(evento=evento, estado__in=["pagada", "devuelta"]).annotate(
        devuelto=Sum("devoluciones__monto", filter=~Q(devoluciones__estado="fallida"))
    )
    t = {"bruto": 0, "descuentos": 0, "devoluciones": 0, "comision": 0, "ordenes": 0}
    por_medio = {}
    for o in ordenes:
        devuelto = o.devuelto or 0
        pagado = o.total - devuelto
        comision = int((Decimal(pagado) * o.comision_porcentaje / 100).quantize(Decimal(1), ROUND_HALF_UP))
        t["bruto"] += o.subtotal
        t["descuentos"] += o.descuento
        t["devoluciones"] += devuelto
        t["comision"] += comision
        t["ordenes"] += 1
        m = por_medio.setdefault(o.get_medio_pago_display() or "Sin registro", {"ordenes": 0, "pagado": 0})
        m["ordenes"] += 1
        m["pagado"] += pagado
    t["neto"] = t["bruto"] - t["descuentos"] - t["devoluciones"] - t["comision"]
    t["por_medio"] = sorted(por_medio.items())
    return t


def ventas_por_tipo(evento) -> list:
    """Vendidas y disponibles de cada tipo."""
    cupos = Cupos(evento)
    vigentes = dict(
        Ticket.objects.filter(evento=evento, orden__estado="pagada").exclude(estado="anulado")
        .values_list("tipo").annotate(n=Count("id")).order_by()
    )
    return [
        {"nombre": t.nombre, "vendidas": vigentes.get(t.id, 0), "cupo": t.cupo, "disponibles": cupos.libres(t),
         "activo": t.activo}
        for t in evento.tipos.order_by("nombre")
    ]
