import json
import logging

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from accounts.limites import limitar
from core.webpay import wb
from events.models import Evento
from orders.services.checkout import (
    CompraError,
    corresponde,
    crear_orden_pendiente,
    datos_de_pago,
    esta_autorizado,
    finalizar_pago_y_generar_codigo,
)
from orders.services.correo import enviar_confirmacion
from tickets.models import TipoTicket
from .forms import CompradorForm
from .models import Orden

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
    # Mostrar sólo tipos activos; si luego agregás visibilidad por fechas/stock, lo ajustamos aquí
    tipos = TipoTicket.objects.filter(evento=event, activo=True).order_by("nombre")
    context = {
        "event": event,
        "tipos": tipos,
    }
    return render(request, "orders/public_checkout_step1.html", context)




@never_cache
def public_checkout_success(request, codigo):
    """El código de la orden es secreto: quien tiene el enlace es quien compró."""
    orden = get_object_or_404(Orden, codigo=codigo, estado="pagada")
    if not orden.enlace_vigente():
        return _pagina_error(request, orden.evento, "link-expired")
    tickets = orden.tickets.exclude(estado="anulado").select_related("tipo")

    contexto = {
        "orden": orden,
        "evento": orden.evento,
        "tickets": tickets,
    }
    return render(request, "orders/public_checkout_success.html", contexto)




def checkout_step3_form(request, slug):
    event = get_object_or_404(Evento.objects.a_la_venta(), slug=slug)

    buyer = None
    if request.user.is_authenticated:
        u = request.user
        profile = getattr(u, "profile", None)

        buyer = {
            # Datos personales
            "nombres": getattr(profile, "nombres", "") or getattr(u, "first_name", ""),
            "apellido1": getattr(profile, "apellido1", "") or getattr(u, "last_name", ""),
            "apellido2": getattr(profile, "apellido2", ""),

            # Email
            "email": u.email or "",
            "email2": u.email or "",

            # Teléfono
            "telefono": getattr(profile, "telefono_movil", ""),

            # Documento (si los tienes en el perfil)
            "doc_tipo": (getattr(profile, "tipo_doc", "") or "RUT").lower(),  # "rut" o "passport"
            "documento": getattr(profile, "numero_documento", ""),

            # Ubicación
            "pais": getattr(profile, "pais", "") or "CL",
            "region": getattr(profile, "region", ""),
            "ciudad": getattr(profile, "ciudad", ""),
            "comuna": getattr(profile, "comuna", ""),

            # Empresa / cargo / rubro (si existen en el perfil)
            "empresa": getattr(profile, "empresa", ""),
            "cargo": getattr(profile, "cargo", ""),
            "rubro": getattr(profile, "rubro", ""),
        }

    context = {
        "event": event,
        "buyer": buyer,
    }
    return render(request, "orders/public_checkout_step3.html", context)


@require_POST
@limitar("comprar", 30, 10)
def public_checkout_pay(request, slug):
    """
    Crea la orden pendiente con lo que eligió la persona e inicia el pago en Webpay.

    Del navegador se reciben tipos, cantidades, código y correo. Nunca montos.
    """
    evento = get_object_or_404(Evento.objects.a_la_venta(), slug=slug)

    form = CompradorForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Ingresa un correo válido para recibir tus tickets.")
        return redirect("orders:public-checkout-step3", slug=slug)

    try:
        items = json.loads(request.POST.get("items") or "[]")
    except ValueError:
        items = []

    try:
        orden = crear_orden_pendiente(
            evento=evento,
            comprador_email=form.cleaned_data["email"].lower(),
            items=items,
            promo_code=request.POST.get("promo_code"),
        )
    except CompraError as e:
        messages.error(request, str(e))
        return redirect("orders:public-checkout-step1", slug=slug)

    # Entradas gratuitas o 100% descontadas: no pasan por Webpay
    if orden.total == 0:
        finalizar_pago_y_generar_codigo(orden, medio_pago="gratis")
        enviar_confirmacion(orden, request)
        return redirect("orders:public-checkout-success", codigo=orden.codigo)

    # URL a la que Webpay volverá después del pago
    return_url = request.build_absolute_uri(
        reverse("orders:webpay-return", kwargs={"slug": slug})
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
        orden.estado = "rechazada"
        orden.save(update_fields=["estado"])
        return _pagina_error(request, evento, "webpay-error")

    orden.webpay_token = token
    orden.save(update_fields=["webpay_token"])

    # Redirigimos al formulario de Webpay con el token_ws
    return redirect(f"{url}?token_ws={token}")


def _pagina_error(request, evento, reason, orden=None):
    return render(
        request,
        "orders/public_checkout_error.html",
        {"event": evento, "reason": reason, "orden": orden},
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
        return _pagina_error(request, evento, "cancelled")

    if not token:
        reason = "timeout" if datos.get("TBK_ORDEN_COMPRA") else "missing-token"
        return _pagina_error(request, evento, reason)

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

    if not esta_autorizado(tx):
        Orden.objects.filter(pk=orden.pk).exclude(
            estado__in=["pagada", "devuelta"]
        ).update(estado="rechazada")
        return _pagina_error(request, evento, "not-authorized")

    if not corresponde(tx, orden):
        logger.error("El pago de la orden %s no coincide con lo cobrado", orden.id)
        return _pagina_error(request, evento, "unconfirmed", orden)

    es_nueva = finalizar_pago_y_generar_codigo(
        orden,
        medio_pago="webpay",
        datos_pago=datos_de_pago(tx),
    )
    if es_nueva:
        enviar_confirmacion(orden, request)
    return redirect("orders:public-checkout-success", codigo=orden.codigo)
