# orders/services/ventas.py
"""Las cifras de dinero de un evento, siempre a partir de lo que se cobró de verdad."""
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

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


DIAS_CURVA = 30


def reporte_cuenta(cuenta) -> dict:
    """Todos los eventos de una productora juntos, y sus ventas de los últimos 30 días."""
    filas, total = [], {"entradas": 0, "bruto": 0, "devoluciones": 0, "neto": 0}
    for evento in cuenta.eventos.exclude(estado="borrador"):
        dinero = liquidacion(evento)
        vigentes = Ticket.objects.filter(evento=evento, orden__estado="pagada").exclude(estado="anulado")
        entradas = vigentes.count()
        usadas = vigentes.filter(estado="quemado").count()
        filas.append({
            "evento": evento, "entradas": entradas, "dinero": dinero,
            "asistencia": round(usadas * 100 / entradas) if entradas else None,
        })
        total["entradas"] += entradas
        for c in ("bruto", "devoluciones", "neto"):
            total[c] += dinero[c]

    hoy = timezone.localdate()
    desde = hoy - timedelta(days=DIAS_CURVA - 1)
    por_dia = dict(
        Orden.objects.filter(cuenta=cuenta, estado__in=["pagada", "devuelta"], pagada_en__date__gte=desde)
        .annotate(dia=TruncDate("pagada_en")).values_list("dia").annotate(n=Sum("total")).order_by()
    )
    dias = [desde + timedelta(days=i) for i in range(DIAS_CURVA)]
    return {
        "filas": filas, "total": total,
        "curva": {"dias": [f"{d:%d-%m}" for d in dias], "montos": [por_dia.get(d, 0) for d in dias]},
    }
