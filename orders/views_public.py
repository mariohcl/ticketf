import logging
import uuid

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from accounts.limites import anotar, limitar
from core.webpay import wb
from events.models import Evento
from orders.services.checkout import (
    CompraError,
    crear_orden_pendiente,
    finalizar_pago_y_generar_codigo,
    revisar_maximo_por_persona,
)
from orders.services.correo import enviar_confirmacion, enviar_recuperacion, enviar_ticket
from orders.services.cupos import reserva_viva, tipos_para_vender
from orders.services.pagos import resolver_pago
from orders.services.traspaso import traspasar
from .forms import CompradorForm, CorreoForm, TraspasoForm
from .models import Orden, Ticket
from .utils import qr_data_url

logger = logging.getLogger(__name__)


def home_public(request):
    eventos = Evento.objects.a_la_venta().order_by("-fecha_inicio")[:20]
    return render(request, "orders/public_home.html", {"eventos": eventos})


def event_public_detail(request, slug):
    event = get_object_or_404(Evento.objects.a_la_venta(), slug=slug)
    context = {
        "event": event,
    }
    return render(request, "orders/public_event_detail.html", context)

def checkout_step1(request, slug):
    event = get_object_or_404(Evento.objects.a_la_venta(), slug=slug)
    tipos = tipos_para_vender(event)
    context = {
        "event": event,
        "tipos": tipos,
        "se_puede_comprar": any(t.estado_venta == "disponible" for t in tipos),
        # Si algo falló, la persona no vuelve a elegir desde cero
        "elegido": request.session.pop("carrito", {}),
    }
    return render(request, "orders/public_checkout_step1.html", context)


@require_POST
@limitar("reservar", 30, 10)
def checkout_reservar(request, slug):
    """Aparta las entradas elegidas y pasa a los datos del comprador."""
    evento = get_object_or_404(Evento.objects.a_la_venta(), slug=slug)
    elegido = {k[9:]: v for k, v in request.POST.items() if k.startswith("cantidad_")}

    # Una reserva por persona y evento: la nueva suelta la anterior
    reservas = request.session.get("reservas", {})
    Orden.objects.filter(reserva_viva(), codigo=reservas.get(str(evento.id))).update(
        estado="vencida", reserva_hasta=None
    )
    try:
        orden = crear_orden_pendiente(
            evento=evento,
            items=[{"tipo_ticket_id": k, "cantidad": v or 0} for k, v in elegido.items()],
            promo_code=request.POST.get("promo_code"),
        )
    except CompraError as e:
        messages.error(request, str(e))
        request.session["carrito"] = elegido
        return redirect("orders:public-checkout-step1", slug=slug)

    request.session["reservas"] = {**reservas, str(evento.id): str(orden.codigo)}
    return redirect("orders:public-checkout-step3", codigo=orden.codigo)




@never_cache
def public_checkout_success(request, codigo):
    """El código de la orden es secreto: quien tiene el enlace es quien compró."""
    orden = get_object_or_404(Orden, codigo=codigo, estado="pagada")
    if not orden.enlace_vigente():
        return _pagina_error(request, orden.evento, "link-expired")
    # Las traspasadas ya son de otra persona: se nombran, pero sin su código
    tickets = [
        t for t in orden.tickets.select_related("tipo", "evento", "orden")
        if t.estado != "anulado"
    ]

    contexto = {
        "orden": orden,
        "evento": orden.evento,
        "tickets": tickets,
    }
    return render(request, "orders/public_checkout_success.html", contexto)




def _reserva_o_nada(codigo):
    return (
        Orden.objects.select_related("evento").filter(reserva_viva(), codigo=codigo).first()
    )


def _reserva_vencida(request, codigo):
    """La orden ya no aparta nada: si se pagó va a los tickets, si no, a comprar de nuevo."""
    orden = get_object_or_404(Orden.objects.select_related("evento"), codigo=codigo)
    if orden.estado == "pagada":
        return redirect("orders:public-checkout-success", codigo=orden.codigo)
    messages.error(request, "Se acabó el tiempo de tu reserva. Elige tus entradas de nuevo.")
    return redirect("orders:public-checkout-step1", slug=orden.evento.slug)


@never_cache
def checkout_step3_form(request, codigo):
    orden = _reserva_o_nada(codigo)
    if not orden:
        return _reserva_vencida(request, codigo)

    datos = {"email": orden.comprador_email, "nombre": orden.comprador_nombre}
    if request.user.is_authenticated and not orden.comprador_email:
        datos = {"email": request.user.email, "nombre": request.user.get_full_name()}

    return render(request, "orders/public_checkout_step3.html", {
        "event": orden.evento,
        "orden": orden,
        "items": orden.items.select_related("tipo", "etapa"),
        "datos": datos,
        "pide_patente": orden.items.filter(tipo__is_parking=True).exists(),
        "segundos": max(0, int((orden.reserva_hasta - timezone.now()).total_seconds())),
    })


@require_POST
def checkout_cancelar(request, codigo):
    """Suelta las entradas para que otra persona las pueda comprar."""
    orden = get_object_or_404(Orden.objects.select_related("evento"), codigo=codigo)
    Orden.objects.filter(reserva_viva(), pk=orden.pk).update(estado="anulada", reserva_hasta=None)
    return redirect("orders:public-event", slug=orden.evento.slug)


@require_POST
@limitar("comprar", 30, 10)
def public_checkout_pay(request, codigo):
    """
    Guarda los datos del comprador e inicia el pago en Webpay.

    Del navegador se reciben solo nombre, correo y patente. El monto es el de la reserva.
    """
    orden = _reserva_o_nada(codigo)
    if not orden:
        return _reserva_vencida(request, codigo)
    evento = orden.evento
    get_object_or_404(Evento.objects.a_la_venta(), pk=evento.pk)

    items = list(orden.items.select_related("tipo"))
    form = CompradorForm(request.POST, pide_patente=any(i.tipo.is_parking for i in items))
    if not form.is_valid():
        for errores in form.errors.values():
            messages.error(request, errores[0])
        return redirect("orders:public-checkout-step3", codigo=codigo)

    orden.comprador_email = form.cleaned_data["email"].lower()
    orden.comprador_nombre = form.cleaned_data["nombre"]
    orden.patente = form.cleaned_data["patente"]
    try:
        revisar_maximo_por_persona(
            evento, orden.comprador_email, [{"tipo": i.tipo, "cantidad": i.cantidad} for i in items]
        )
    except CompraError as e:
        messages.error(request, str(e))
        return redirect("orders:public-checkout-step3", codigo=codigo)

    # Cada intento lleva un número nuevo. Si paga con uno anterior, Webpay lo revierte solo,
    # porque nadie lo confirma.
    orden.estado = "pendiente"
    orden.buy_order = f"TF{orden.id}-{uuid.uuid4().hex[:8]}"
    orden.webpay_token = None
    guardada = Orden.objects.filter(reserva_viva(), pk=orden.pk).update(**{
        c: getattr(orden, c)
        for c in ("comprador_email", "comprador_nombre", "patente", "estado", "buy_order", "webpay_token")
    })
    if not guardada:
        return _reserva_vencida(request, codigo)

    # Entradas gratuitas o 100% descontadas: no pasan por Webpay
    if orden.total == 0:
        if finalizar_pago_y_generar_codigo(orden, medio_pago="gratis"):
            enviar_confirmacion(orden, request)
        return redirect("orders:public-checkout-success", codigo=orden.codigo)

    # URL a la que Webpay volverá después del pago
    return_url = request.build_absolute_uri(
        reverse("orders:webpay-return", kwargs={"slug": evento.slug})
    )

    try:
        resp = wb().create(
            buy_order=orden.buy_order,
            session_id=f"orden-{orden.id}",
            amount=orden.total,
            return_url=return_url,
        )
        token, url = resp["token"], resp["url"]
    except Exception:
        logger.exception("Webpay no pudo iniciar el pago de la orden %s", orden.id)
        Orden.objects.filter(pk=orden.pk, estado="pendiente").update(estado="rechazada")
        return _pagina_error(request, evento, "webpay-error", orden)

    Orden.objects.filter(pk=orden.pk).update(webpay_token=token)

    # Redirigimos al formulario de Webpay con el token_ws
    return redirect(f"{url}?token_ws={token}")


def _pagina_error(request, evento, reason, orden=None):
    return render(
        request,
        "orders/public_checkout_error.html",
        {
            "event": evento, "reason": reason, "orden": orden,
            "reserva_viva": bool(orden and _reserva_o_nada(orden.codigo)),
        },
    )


def _confirmar_en_webpay(orden, token):
    """Confirma el pago. Si ya se había confirmado, consulta cómo terminó."""
    try:
        return wb().commit(token)
    except Exception:
        logger.warning("Webpay no confirmó la orden %s; se consulta su estado", orden.id)
        return wb().status(token)


@csrf_exempt
def webpay_return(request, slug):
    """
    Vuelta desde Webpay. No depende de la sesión: la orden se busca por el token.

    - token_ws: terminó el formulario de pago (aprobado o rechazado).
    - TBK_TOKEN: la persona anuló, o hubo un error en el formulario.
    - Solo TBK_ORDEN_COMPRA: se acabó el tiempo para pagar.
    """
    datos = request.POST if request.method == "POST" else request.GET
    token, token_anulado = datos.get("token_ws"), datos.get("TBK_TOKEN")

    orden = None
    if token_anulado or token:
        orden = (
            Orden.objects.select_related("evento")
            .filter(webpay_token=token_anulado or token).first()
        )
    evento = orden.evento if orden else Evento.objects.filter(slug=slug).first()

    if token_anulado:
        if orden:
            Orden.objects.filter(pk=orden.pk, estado="pendiente").update(estado="anulada")
        return _pagina_error(request, evento, "cancelled", orden)

    if not token:
        reason = "timeout" if datos.get("TBK_ORDEN_COMPRA") else "missing-token"
        # El número de intento lleva una parte al azar: solo lo conoce quien inició el pago
        orden = Orden.objects.filter(buy_order=datos.get("TBK_ORDEN_COMPRA") or None).first()
        return _pagina_error(request, evento, reason, orden)

    if not orden:
        return _pagina_error(request, evento, "missing-order")

    # Si recarga la página, se muestra la misma orden
    if orden.estado == "pagada":
        return redirect("orders:public-checkout-success", codigo=orden.codigo)

    try:
        tx = _confirmar_en_webpay(orden, token)
    except Exception:
        # No se sabe si se pagó: queda pendiente para revisarla
        logger.exception("No se pudo confirmar ni consultar la orden %s", orden.id)
        return _pagina_error(request, evento, "unconfirmed", orden)

    resultado = resolver_pago(orden, tx, request)
    if resultado == "pagada":
        return redirect("orders:public-checkout-success", codigo=orden.codigo)
    reason = {"rechazada": "not-authorized", "sin_cupo": "sold-out"}.get(resultado, "unconfirmed")
    orden.refresh_from_db()
    return _pagina_error(request, evento, reason, orden)


# ---------- Después de comprar ----------
def _se_puede_cambiar(ticket):
    """Nombre y traspaso: solo entradas sin usar, de una compra vigente y antes de que termine el evento."""
    fin = ticket.evento.fecha_termino or ticket.evento.fecha_inicio
    return (
        ticket.estado == "disponible" and ticket.orden.estado == "pagada" and ticket.evento.estado != "cancelado"
        and (not fin or timezone.localdate() <= fin)
        and not ticket.devoluciones.filter(estado="por_revisar").exists()
    )


@never_cache
def public_ticket(request, code):
    """La entrada en el celular. Quien tiene el código la puede usar, igual que con el QR."""
    ticket = get_object_or_404(Ticket.objects.select_related("tipo", "evento", "orden"), code=code)
    if ticket.estado == "anulado" or not ticket.orden.enlace_vigente():
        return _pagina_error(request, ticket.evento, "ticket-cancelled")
    return render(request, "orders/public_ticket.html", {
        "ticket": ticket, "qr": qr_data_url(str(ticket.code)), "se_puede_cambiar": _se_puede_cambiar(ticket),
    })


@require_POST
@limitar("cambiar-ticket", 40, 10)
def ticket_nombre(request, code):
    ticket = get_object_or_404(Ticket.objects.select_related("tipo", "evento", "orden"), code=code)
    if _se_puede_cambiar(ticket):
        ticket.asistente_nombre = " ".join(request.POST.get("nombre", "").split())[:150]
        ticket.save(update_fields=["asistente_nombre"])
        messages.success(request, "Guardamos el nombre.")
    else:
        messages.error(request, "Esta entrada ya no se puede cambiar.")
    return redirect("orders:public-ticket", code=ticket.code)


@limitar("traspasar", 20, 10)
def ticket_traspasar(request, code):
    """Anula el código actual y emite otro a nombre de la persona nueva."""
    ticket = get_object_or_404(Ticket.objects.select_related("tipo", "evento", "orden"), code=code)
    if not ticket.evento.permite_traspaso or not _se_puede_cambiar(ticket):
        messages.error(request, "Esta entrada no se puede traspasar.")
        return redirect("orders:public-ticket", code=ticket.code)

    form = TraspasoForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        de = ticket.asistente_nombre or ticket.orden.comprador_nombre or "Alguien"
        nuevo = traspasar(ticket, **form.cleaned_data)
        if not nuevo:
            messages.error(request, "Esta entrada ya no se puede traspasar.")
            return redirect("orders:public-ticket", code=ticket.code)
        enviado = enviar_ticket(
            nuevo, "orders/email_traspaso.txt", f"Tu entrada para {nuevo.evento.nombre}", request, de=de
        )
        return render(request, "orders/public_traspaso_listo.html", {"ticket": nuevo, "enviado": enviado})
    return render(request, "orders/public_traspaso.html", {"ticket": ticket, "form": form})


@limitar("recuperar-entradas", 5, 60)
def recuperar_entradas(request):
    """
    Envía los enlaces al correo de la compra. La respuesta es siempre la misma,
    para no revelar quién compró.
    """
    if request.method == "POST":
        form = CorreoForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data["email"].lower()
            if anotar("recuperar-correo", email, 60) <= 3:
                enviar_recuperacion(email, request)
        return render(request, "orders/public_recuperar.html", {"listo": True})
    return render(request, "orders/public_recuperar.html", {"listo": False})
