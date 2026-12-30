# accounts/limites.py
from datetime import timedelta
from functools import wraps

from django.db.models import F
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.utils.crypto import salted_hmac

from core.red import ip_cliente
from .models import LimiteIntentos


def _clave(nombre, valor):
    # Se guarda un resumen, no la IP ni el correo
    return salted_hmac("limites", f"{nombre}:{valor}", algorithm="sha256").hexdigest()


def anotar(nombre, valor, minutos) -> int:
    """Suma un intento y devuelve cuántos van en la ventana actual."""
    clave, ahora = _clave(nombre, valor), timezone.now()
    LimiteIntentos.objects.get_or_create(clave=clave, defaults={"inicio": ahora})
    LimiteIntentos.objects.filter(
        clave=clave, inicio__lt=ahora - timedelta(minutes=minutos)
    ).update(inicio=ahora, cantidad=0)
    LimiteIntentos.objects.filter(clave=clave).update(cantidad=F("cantidad") + 1)
    return LimiteIntentos.objects.get(clave=clave).cantidad


def agotado(nombre, valor, maximo, minutos) -> bool:
    """¿Ya usó todos sus intentos? No suma uno nuevo."""
    return LimiteIntentos.objects.filter(
        clave=_clave(nombre, valor),
        inicio__gte=timezone.now() - timedelta(minutes=minutos),
        cantidad__gte=maximo,
    ).exists()


def olvidar(nombre, valor):
    LimiteIntentos.objects.filter(clave=_clave(nombre, valor)).delete()


def respuesta_limite(request, json=False):
    mensaje = "Demasiados intentos. Espera unos minutos y prueba de nuevo."
    if json:
        return JsonResponse(
            {"ok": False, "error": "TOO_MANY", "message": mensaje, "detail": mensaje}, status=429
        )
    return render(request, "accounts/demasiados_intentos.html", {"mensaje": mensaje}, status=429)


def limitar(nombre, maximo, minutos, por="ip", json=False):
    """Limita los POST de una vista, por IP o por usuario."""
    def deco(vista):
        @wraps(vista)
        def _limitada(request, *args, **kwargs):
            if request.method == "POST":
                valor = request.user.pk if por == "usuario" else ip_cliente(request)
                if anotar(nombre, valor, minutos) > maximo:
                    return respuesta_limite(request, json)
            return vista(request, *args, **kwargs)
        return _limitada
    return deco
