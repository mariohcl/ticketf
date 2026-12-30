# orders/services/checkout.py
import uuid
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone

from orders.models import Orden, OrdenItem, SharedPurchaseCode, Ticket
from tickets.models import DiscountCode, TipoTicket

# Mientras alguien paga, su código queda apartado este tiempo
MINUTOS_RESERVA_CODIGO = 20


class CompraError(ValueError):
    """La compra no se puede hacer. El mensaje se le muestra al comprador."""


def armar_carrito(evento, items):
    """
    Convierte lo que envía el navegador en un carrito confiable.

    De afuera solo se aceptan el tipo y la cantidad: el precio sale de la base.
    items: [{"tipo_ticket_id": 1, "cantidad": 2}, ...]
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
    tipos = {t.id: t for t in TipoTicket.objects.filter(evento=evento, activo=True)}

    carrito = []
    for tipo_id, cantidad in cantidades.items():
        tipo = tipos.get(tipo_id)
        if not tipo:
            raise CompraError("Uno de los tickets ya no está disponible.")
        if cantidad > tipo.max_por_orden:
            raise CompraError(f"Puedes comprar hasta {tipo.max_por_orden} de «{tipo.nombre}».")
        carrito.append({
            "tipo": tipo,
            "cantidad": cantidad,
            "precio_unitario": Decimal(tipo.precio_venta),
        })
    return carrito


def calcular_subtotal(carrito) -> int:
    return int(sum(c["precio_unitario"] * c["cantidad"] for c in carrito))


def _usos_apartados(**filtro) -> int:
    desde = timezone.now() - timedelta(minutes=MINUTOS_RESERVA_CODIGO)
    return Orden.objects.filter(
        estado="pendiente", created_at__gte=desde, **filtro
    ).aggregate(n=Sum("usos_codigo"))["n"] or 0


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


@transaction.atomic
def crear_orden_pendiente(*, evento, comprador_email, items, promo_code=None):
    """Crea la orden con sus montos. Todavía no emite tickets."""
    carrito = armar_carrito(evento, items)

    _revisar_maximo_por_persona(evento, comprador_email, carrito)

    # Si la misma persona vuelve a intentarlo, su intento anterior deja de apartar el código.
    # Si aun así lo paga, el pago se respeta.
    Orden.objects.filter(
        evento=evento, comprador_email__iexact=comprador_email, estado="pendiente"
    ).update(estado="vencida")

    codigo = aplicar_codigo(evento, carrito, promo_code, bloquear=True)
    subtotal = calcular_subtotal(carrito)

    orden = Orden.objects.create(
        cuenta=evento.cuenta,
        evento=evento,
        comprador_email=comprador_email,
        subtotal=subtotal,
        total=subtotal - codigo.get("descuento", 0),
        **codigo,
    )
    orden.buy_order = f"TF{orden.id}-{uuid.uuid4().hex[:8]}"
    orden.save(update_fields=["buy_order"])

    OrdenItem.objects.bulk_create([
        OrdenItem(
            orden=orden, tipo=c["tipo"], cantidad=c["cantidad"],
            precio_unitario=int(c["precio_unitario"]),
        )
        for c in carrito
    ])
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


def _revisar_maximo_por_persona(evento, email, carrito):
    nuevas = sum(c["cantidad"] for c in carrito if not c["tipo"].is_parking)
    compradas = Ticket.objects.filter(
        evento=evento, orden__comprador_email__iexact=email, orden__estado="pagada", tipo__is_parking=False,
    ).exclude(estado="anulado").exclude(orden__medio_pago="manual").count()
    if compradas + nuevas > evento.max_por_persona:
        raise CompraError(f"El máximo para este evento es de {evento.max_por_persona} entradas por persona.")


def _count_non_parking_tickets(orden):
    return orden.tickets.filter(tipo__is_parking=False).count()


@transaction.atomic
def finalizar_pago_y_generar_codigo(orden, *, medio_pago, datos_pago=None):
    """
    Marca la orden como pagada y emite sus tickets. Es el único lugar que lo hace.

    Se puede llamar varias veces: solo la primera emite. Devuelve True si fue esta.
    """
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

    for item in orden.items.select_related("tipo"):
        for _ in range(item.cantidad):
            Ticket.objects.create(
                orden=orden, evento=orden.evento, tipo=item.tipo, precio=item.precio_unitario,
                asistente_email=orden.comprador_email,
            )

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
