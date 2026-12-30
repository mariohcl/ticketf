# orders/services/checkout.py
from datetime import timedelta

from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone

from events.models import Evento
from orders.models import Orden, OrdenItem, SharedPurchaseCode, Ticket
from .cupos import MINUTOS_RESERVA, Cupos, reserva_viva
from tickets.models import DiscountCode, TipoTicket


class CompraError(ValueError):
    """La compra no se puede hacer. El mensaje se le muestra al comprador."""


class SinCupo(Exception):
    """El pago llegó cuando la reserva había vencido y ya no quedan entradas."""


def armar_carrito(evento, items, *, desde_panel=False, cortesia=False):
    """
    Convierte lo que envía el navegador en un carrito confiable.

    De afuera solo se aceptan el tipo y la cantidad: el precio y el cupo salen de la base.
    items: [{"tipo_ticket_id": 1, "cantidad": 2}, ...]
    El panel puede vender fuera de fecha y sin máximo por compra, pero nunca sobre el cupo.
    """
    cantidades = {}
    if not isinstance(items, list):
        raise CompraError("No hay tickets en el carrito.")

    for it in items:
        try:
            tipo_id, cantidad = int(it["tipo_ticket_id"]), int(it["cantidad"])
        except (KeyError, TypeError, ValueError, OverflowError):
            raise CompraError("La selección de tickets no es válida.")
        if cantidad < 0:
            raise CompraError("La cantidad de tickets no es válida.")
        if cantidad:
            cantidades[tipo_id] = cantidades.get(tipo_id, 0) + cantidad

    if not cantidades:
        raise CompraError("No hay tickets en el carrito.")

    # Se compara en Python para no pasarle a la base números enormes
    tipos = {t.id: t for t in TipoTicket.objects.filter(evento=evento, activo=True).prefetch_related("etapas")}
    cupos = Cupos(evento)

    carrito, pedidos = [], []
    for tipo_id, cantidad in cantidades.items():
        tipo = tipos.get(tipo_id)
        if not tipo:
            raise CompraError("Uno de los tickets ya no está disponible.")
        if not desde_panel:
            estado = cupos.estado(tipo)
            if estado == "proximamente":
                raise CompraError(f"La venta de «{tipo.nombre}» todavía no comienza.")
            if estado == "cerrada":
                raise CompraError(f"La venta de «{tipo.nombre}» ya terminó.")
            if cantidad > tipo.max_por_orden:
                raise CompraError(f"Puedes comprar hasta {tipo.max_por_orden} de «{tipo.nombre}».")
            if cantidad < tipo.min_por_orden:
                raise CompraError(f"El mínimo de «{tipo.nombre}» es {tipo.min_por_orden}.")
        libres = cupos.libres(tipo)
        if libres is not None and cantidad > libres:
            raise CompraError(
                f"Quedan {libres} de «{tipo.nombre}»." if libres else f"«{tipo.nombre}» está agotado."
            )
        pedidos.append((tipo, cantidad))
        tramos = [(None, 0, cantidad)] if cortesia else cupos.tramos(tipo, cantidad)
        for etapa, precio, n in tramos:
            carrito.append({"tipo": tipo, "etapa": etapa, "cantidad": n, "precio_unitario": precio})

    if not cupos.alcanza(pedidos):
        raise CompraError(f"Quedan {cupos.libres_evento()} entradas para este evento.")
    return carrito


def calcular_subtotal(carrito) -> int:
    return int(sum(c["precio_unitario"] * c["cantidad"] for c in carrito))


def _usos_apartados(**filtro) -> int:
    return Orden.objects.filter(reserva_viva(), **filtro).aggregate(n=Sum("usos_codigo"))["n"] or 0


def aplicar_codigo(evento, carrito, codigo, bloquear=False):
    """
    Valida un código contra el carrito y devuelve los campos que guarda la orden.
    Con bloquear=True hay que llamarla dentro de una transacción.
    """
    codigo = str(codigo or "").strip()
    if not codigo:
        return {}

    subtotal = calcular_subtotal(carrito)
    descuentos, compartidos = DiscountCode.objects.all(), SharedPurchaseCode.objects.all()
    if bloquear:
        descuentos, compartidos = descuentos.select_for_update(), compartidos.select_for_update()

    # 1) Código de descuento del organizador
    dc = descuentos.filter(evento=evento, codigo__iexact=codigo, activo=True).first()
    if dc:
        hoy = timezone.localdate()
        if dc.vigente_desde and hoy < dc.vigente_desde:
            raise CompraError("El código aún no está vigente.")
        if dc.vigente_hasta and hoy > dc.vigente_hasta:
            raise CompraError("El código ya no está vigente.")
        if dc.usos_actuales + _usos_apartados(discount_code=dc) >= dc.usos_maximos:
            raise CompraError("Este código alcanzó su límite de usos.")
        if dc.tipo_ticket_id and not any(c["tipo"].id == dc.tipo_ticket_id for c in carrito):
            raise CompraError("Este código requiere un tipo de ticket específico en el carrito.")
        descuento = min(dc.monto_descuento, subtotal)
        if descuento <= 0:
            raise CompraError("El código no genera descuento con este carrito.")
        return {
            "codigo_descuento": dc.codigo, "discount_code": dc,
            "usos_codigo": 1, "descuento": descuento,
        }

    # 2) Código compartible, solo si el organizador lo activó en el evento
    sc = compartidos.filter(evento=evento, code=codigo).first() if evento.codigo_compartido else None
    if sc and sc.is_valid_now():
        libres = sc.remaining_uses - _usos_apartados(shared_code=sc)
        descuento, usos = aplicar_shared_code_en_carrito(carrito, libres)
        if descuento <= 0:
            raise CompraError("El código de cortesía no se puede aplicar a este carrito.")
        return {
            "codigo_descuento": sc.code, "shared_code": sc,
            "usos_codigo": usos, "descuento": descuento,
        }

    raise CompraError("El código ingresado no es válido.")


def aplicar_shared_code_en_carrito(carrito, usos_disponibles):
    """
    Hace gratis las entradas más caras hasta agotar los usos. Excluye estacionamiento.
    Devuelve (descuento, usos).
    """
    entradas = [c for c in carrito if not c["tipo"].is_parking and c["precio_unitario"] > 0]
    entradas.sort(key=lambda c: c["precio_unitario"], reverse=True)

    descuento, usos = 0, 0
    for c in entradas:
        aplicar_a = min(c["cantidad"], max(0, usos_disponibles - usos))
        descuento += int(c["precio_unitario"]) * aplicar_a
        usos += aplicar_a
    return descuento, usos


def bloquear_evento(evento):
    """Las ventas de un mismo evento pasan de a una: así dos personas no toman la última entrada."""
    return Evento.objects.select_for_update().get(pk=evento.pk)


@transaction.atomic
def crear_orden_pendiente(
    *, evento, items, comprador_email="", comprador_nombre="", promo_code=None,
    desde_panel=False, cortesia=False, creada_por=None,
):
    """Aparta las entradas y guarda sus montos. Todavía no emite tickets."""
    evento = bloquear_evento(evento)
    carrito = armar_carrito(evento, items, desde_panel=desde_panel, cortesia=cortesia)
    if comprador_email and not desde_panel:
        revisar_maximo_por_persona(evento, comprador_email, carrito)
    if cortesia:
        _revisar_cortesias(evento, carrito)

    codigo = aplicar_codigo(evento, carrito, promo_code, bloquear=True)
    subtotal = calcular_subtotal(carrito)

    orden = Orden.objects.create(
        cuenta=evento.cuenta,
        evento=evento,
        comprador_email=comprador_email,
        comprador_nombre=comprador_nombre,
        subtotal=subtotal,
        total=subtotal - codigo.get("descuento", 0),
        reserva_hasta=timezone.now() + timedelta(minutes=MINUTOS_RESERVA),
        comision_porcentaje=0 if desde_panel else evento.cuenta.comision_porcentaje,
        creada_por=creada_por,
        **codigo,
    )
    OrdenItem.objects.bulk_create([OrdenItem(orden=orden, **c) for c in carrito])
    return orden


def esta_autorizado(tx) -> bool:
    return tx.get("response_code") == 0 and tx.get("status") == "AUTHORIZED"


def corresponde(tx, orden) -> bool:
    """Lo que autorizó Webpay es exactamente lo que se cobró por esta orden."""
    return tx.get("amount") == orden.total and tx.get("buy_order") == orden.buy_order


def datos_de_pago(tx) -> dict:
    return {
        "authorization_code": str(tx.get("authorization_code") or "")[:10],
        "card_last4": str((tx.get("card_detail") or {}).get("card_number") or "")[-4:],
    }


def revisar_maximo_por_persona(evento, email, carrito):
    nuevas = sum(c["cantidad"] for c in carrito if not c["tipo"].is_parking)
    compradas = Ticket.objects.filter(
        evento=evento, orden__comprador_email__iexact=email, orden__estado="pagada", tipo__is_parking=False,
    ).exclude(estado="anulado").exclude(orden__medio_pago__in=["manual", "cortesia"]).count()
    if compradas + nuevas > evento.max_por_persona:
        raise CompraError(f"El máximo para este evento es de {evento.max_por_persona} entradas por persona.")


def _revisar_cortesias(evento, carrito):
    if evento.cupo_cortesias is None:
        return
    regaladas = Ticket.objects.filter(
        evento=evento, orden__medio_pago="cortesia", orden__estado="pagada"
    ).exclude(estado="anulado").count()
    quedan = max(0, evento.cupo_cortesias - regaladas)
    if sum(c["cantidad"] for c in carrito) > quedan:
        raise CompraError(f"Quedan {quedan} cortesías para este evento.")


def _count_non_parking_tickets(orden):
    return orden.tickets.filter(tipo__is_parking=False).count()


@transaction.atomic
def finalizar_pago_y_generar_codigo(orden, *, medio_pago, datos_pago=None):
    """
    Marca la orden como pagada y emite sus tickets. Es el único lugar que lo hace.

    Se puede llamar varias veces: solo la primera emite. Devuelve True si fue esta.
    """
    evento = bloquear_evento(orden.evento)
    orden.refresh_from_db()
    if orden.estado in ("pagada", "devuelta"):
        return False

    # Pagó tarde: se entrega igual si todavía quedan
    apartada = Orden.objects.filter(reserva_viva(), pk=orden.pk).exists()
    items = list(orden.items.select_related("tipo", "etapa"))
    if not apartada and not Cupos(evento, sin_orden=orden).alcanza([(i.tipo, i.cantidad) for i in items]):
        raise SinCupo

    # El UPDATE condicionado decide quién gana si llegan dos confirmaciones a la vez
    gano = (
        Orden.objects.filter(pk=orden.pk)
        .exclude(estado__in=["pagada", "devuelta"])
        .update(
            estado="pagada", medio_pago=medio_pago, pagada_en=timezone.now(), **(datos_pago or {})
        )
    )
    orden.refresh_from_db()
    if not gano:
        return False

    primero = True
    for item in items:
        for _ in range(item.cantidad):
            Ticket.objects.create(
                orden=orden, evento=evento, tipo=item.tipo, etapa=item.etapa, precio=item.precio_unitario,
                asistente_email=orden.comprador_email,
                # La primera entrada queda a nombre de quien compra; las demás se completan después
                asistente_nombre=orden.comprador_nombre if primero and not item.tipo.is_parking else "",
            )
            primero = primero and item.tipo.is_parking

    if orden.discount_code_id:
        DiscountCode.objects.filter(pk=orden.discount_code_id).update(
            usos_actuales=F("usos_actuales") + orden.usos_codigo
        )
    if orden.shared_code_id:
        SharedPurchaseCode.objects.filter(pk=orden.shared_code_id).update(
            used_count=F("used_count") + orden.usos_codigo
        )

    # Una compra hecha con código compartible no genera otro: sería una cadena sin fin
    n_tickets = _count_non_parking_tickets(orden)
    if orden.evento.codigo_compartido and not orden.shared_code_id and n_tickets > 1:
        SharedPurchaseCode.objects.create(
            orden=orden, evento=orden.evento, max_uses=n_tickets - 1
        )
    return True
