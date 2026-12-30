import json
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.http import JsonResponse, HttpResponseBadRequest
from accounts.limites import limitar
from events.models import Evento
from orders.models import SharedPurchaseCode
from orders.services.checkout import (
    CompraError,
    aplicar_codigo,
    armar_carrito,
    crear_orden_pendiente,
    finalizar_pago_y_generar_codigo,
)
from orders.services.correo import enviar_confirmacion
from .forms import CompradorForm


def _leer_json(request):
    try:
        data = json.loads(request.body.decode("utf-8"))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


@limitar("comprar", 30, 10, json=True)
def checkout_crear_orden(request):
    """
    Crea una orden de entradas GRATUITAS. Si hay algo que pagar, la rechaza:
    esas compras solo se confirman a través de Webpay.

    Espera JSON:
      {
        "evento_slug": "...",
        "items": [{"tipo_ticket_id": 1, "cantidad": 2}, ...],
        "buyer": {"email": "..."},
        "promo_code": "CODIGO"      # opcional
      }

    Responde: {"order_id": <id>, "success_url": "..."}
    """
    if request.method != "POST":
        return JsonResponse({"detail": "Método no permitido."}, status=405)

    data = _leer_json(request)
    if data is None:
        return JsonResponse({"detail": "Payload inválido."}, status=400)

    buyer = data.get("buyer") if isinstance(data.get("buyer"), dict) else {}
    form = CompradorForm({"email": buyer.get("email") or data.get("comprador_email")})
    if not form.is_valid():
        return JsonResponse({"detail": "Falta un correo válido."}, status=400)

    evento = get_object_or_404(Evento.objects.a_la_venta(), slug=str(data.get("evento_slug") or ""))

    try:
        with transaction.atomic():
            orden = crear_orden_pendiente(
                evento=evento,
                comprador_email=form.cleaned_data["email"].lower(),
                items=data.get("items"),
                promo_code=data.get("promo_code"),
            )
            if orden.total > 0:
                # Deshace la orden recién creada
                raise CompraError("Esta compra requiere pago.")
            finalizar_pago_y_generar_codigo(orden, medio_pago="gratis")
    except CompraError as e:
        return JsonResponse({"detail": str(e)}, status=400)

    enviar_confirmacion(orden, request)
    success_url = reverse("orders:public-checkout-success", kwargs={"codigo": orden.codigo})
    return JsonResponse({"order_id": orden.id, "success_url": success_url}, status=201)



@csrf_exempt
def promo_validar(request):
    """
    Esqueleto mínimo para el validador de códigos.
    Hoy no aplica ninguna regla (si envías algo, lo marca válido= True).
    Ajustaremos aquí cuando conectemos tu modelo de descuentos/cortesías.
    """
    try:
        data = json.loads(request.body.decode("utf-8"))
    except Exception:
        data = {}

    code = (data.get("code") or "").strip()
    result = {
        "ok": bool(code),
        "code": code,
        "discount": 0,
        "type": "none",
        "message": "Código aceptado (placeholder)." if code else "Código vacío.",
    }
    return JsonResponse(result, status=200 if code else 400)

@limitar("codigo", 20, 10, json=True)
def validar_promocode(request):
    """
    Valida un código de descuento / cortesía contra el carrito actual.

    El front envía JSON: {"evento_slug": "...", "code": "...", "items": [...]}
    Respuesta: {"ok": true/false, "discount_amount": <int>, "message": "..."}

    Es solo para mostrarlo: al pagar se vuelve a calcular.
    """
    if request.method != "POST":
        return JsonResponse({"ok": False, "message": "Método no permitido."}, status=405)

    data = _leer_json(request)
    if data is None:
        return JsonResponse({"ok": False, "message": "Payload inválido."}, status=400)

    code = str(data.get("code") or "").strip()
    evento_slug = str(data.get("evento_slug") or "").strip()
    if not code or not evento_slug:
        return JsonResponse(
            {"ok": False, "message": "Faltan datos para validar el código."}, status=400
        )

    evento = get_object_or_404(Evento.objects.a_la_venta(), slug=evento_slug)

    try:
        carrito = armar_carrito(evento, data.get("items"))
        codigo = aplicar_codigo(evento, carrito, code)
    except CompraError as e:
        return JsonResponse({"ok": False, "message": str(e)}, status=400)

    descuento = codigo["descuento"]
    miles = f"{descuento:,}".replace(",", ".")
    return JsonResponse({
        "ok": True,
        "kind": "shared" if codigo.get("shared_code") else "fixed",
        "discount_amount": descuento,
        "message": f"Código aplicado. Descuento de ${miles}.",
    })


@limitar("codigo", 20, 10, json=True)
def shared_code_validate(request):
    code = request.POST.get('code', '').strip()
    evento_id = request.POST.get('evento_id')
    if not code or not evento_id:
        return HttpResponseBadRequest("Faltan parámetros")

    try:
        sc = SharedPurchaseCode.objects.get(
            code=code, evento_id=evento_id, evento__codigo_compartido=True
        )
    except (SharedPurchaseCode.DoesNotExist, ValueError):
        return JsonResponse({"ok": False, "reason": "Código inexistente"}, status=404)

    return JsonResponse({
        "ok": sc.is_valid_now(),
        "remaining_uses": sc.remaining_uses,
        "max_uses": sc.max_uses,
        "message": ("Código válido" if sc.is_valid_now() else "Sin usos o expirado")
    })
