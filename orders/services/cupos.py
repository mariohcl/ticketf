# orders/services/cupos.py
"""Cuánto queda por vender y a qué precio."""
from collections import Counter
from datetime import timedelta

from django.db.models import Count, Q, Sum
from django.utils import timezone

from orders.models import OrdenItem, Ticket

MINUTOS_RESERVA = 10
# Quien ya está en Webpay cuando se acaba el tiempo alcanza a terminar de pagar
MINUTOS_GRACIA = 5


def reserva_viva(prefijo=""):
    """Filtro de órdenes sin pagar que todavía apartan entradas."""
    limite = timezone.now() - timedelta(minutes=MINUTOS_GRACIA)
    return Q(**{f"{prefijo}reserva_hasta__gt": limite}) & ~Q(
        **{f"{prefijo}estado__in": ["pagada", "devuelta", "vencida"]}
    )


class Cupos:
    """
    Foto de lo ocupado en un evento: tickets vigentes más reservas vivas.
    Para decidir una venta hay que crearla con el evento bloqueado.
    """

    def __init__(self, evento, sin_orden=None):
        self.evento, self.ahora = evento, timezone.now()
        self.por_tipo, self.por_etapa, self.entradas = Counter(), Counter(), 0

        vigentes = Ticket.objects.filter(evento=evento, orden__estado="pagada").exclude(estado="anulado")
        filas = list(vigentes.values_list("tipo", "tipo__is_parking", "etapa").annotate(n=Count("id")).order_by())
        reservas = OrdenItem.objects.filter(reserva_viva("orden__"), orden__evento=evento)
        if sin_orden:
            reservas = reservas.exclude(orden=sin_orden)
        filas += list(reservas.values_list("tipo", "tipo__is_parking", "etapa").annotate(n=Sum("cantidad")).order_by())

        for tipo, es_estacionamiento, etapa, n in filas:
            self.por_tipo[tipo] += n
            if etapa:
                self.por_etapa[etapa] += n
            if not es_estacionamiento:
                self.entradas += n

    def libres_evento(self):
        return None if self.evento.cupo is None else max(0, self.evento.cupo - self.entradas)

    def libres(self, tipo):
        """Cuántas quedan de un tipo. None: sin límite."""
        limites = []
        if tipo.cupo is not None:
            limites.append(max(0, tipo.cupo - self.por_tipo[tipo.id]))
        if not tipo.is_parking and self.evento.cupo is not None:
            limites.append(self.libres_evento())
        return min(limites) if limites else None

    def estado(self, tipo) -> str:
        if tipo.venta_desde and self.ahora < tipo.venta_desde:
            return "proximamente"
        if tipo.venta_hasta and self.ahora >= tipo.venta_hasta:
            return "cerrada"
        libres = self.libres(tipo)
        if libres is not None and libres < tipo.min_por_orden:
            return "agotado"
        return "disponible"

    def tramos(self, tipo, cantidad):
        """
        Reparte la cantidad entre las etapas abiertas: [(etapa, precio, cantidad), ...].
        Si a la preventa le quedan 2 y piden 3, la tercera va al precio siguiente.
        """
        if tipo.is_free:
            return [(None, 0, cantidad)]
        tramos, faltan = [], cantidad
        for etapa in tipo.etapas.all():
            if not faltan:
                break
            if etapa.hasta and self.ahora >= etapa.hasta:
                continue
            quedan = faltan if etapa.cupo is None else max(0, etapa.cupo - self.por_etapa[etapa.id])
            tomar = min(faltan, quedan)
            if tomar:
                tramos.append((etapa, etapa.precio, tomar))
                faltan -= tomar
        if faltan:
            tramos.append((None, tipo.precio_venta, faltan))
        return tramos

    def alcanza(self, pedidos) -> bool:
        """pedidos: [(tipo, cantidad), ...]"""
        por_tipo, entradas = Counter(), 0
        for tipo, n in pedidos:
            por_tipo[tipo] += n
            entradas += 0 if tipo.is_parking else n
        if self.evento.cupo is not None and entradas > self.libres_evento():
            return False
        return all(self.libres(t) is None or n <= self.libres(t) for t, n in por_tipo.items())


def tipos_para_vender(evento):
    """Los tipos activos, con el precio y el estado que ve el comprador."""
    cupos = Cupos(evento)
    tipos = list(evento.tipos.filter(activo=True).prefetch_related("etapas").order_by("nombre"))
    for t in tipos:
        etapa, precio, _ = cupos.tramos(t, 1)[0]
        libres = cupos.libres(t)
        t.precio_actual, t.etapa_actual, t.estado_venta = precio, etapa, cupos.estado(t)
        t.quedan = libres if libres is not None and libres <= 10 else None
        t.maximo = t.max_por_orden if libres is None else min(t.max_por_orden, libres)
    return tipos
