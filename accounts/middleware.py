# accounts/middleware.py
from urllib.parse import urlencode

from django.conf import settings
from django.shortcuts import redirect
from django.urls import reverse

from .dos_pasos import debe_usarlos
from .models import DosPasos

LIBRES = {"accounts:dos_pasos", "accounts:dos_pasos_activar", "accounts:logout", "logout"}


class DosPasosMiddleware:
    """
    Con la clave correcta pero sin el segundo paso, la sesión no sirve para nada más.
    Va aquí y no en cada vista para que ninguna se olvide, incluido /admin/.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        user = request.user
        if (
            not user.is_authenticated
            or request.session.get("dos_pasos") == user.pk
            or request.resolver_match.view_name in LIBRES
            or request.path.startswith(settings.MEDIA_URL)
        ):
            return None

        if DosPasos.objects.filter(usuario=user, activo=True).exists():
            destino = reverse("accounts:dos_pasos")
        elif debe_usarlos(user):
            destino = reverse("accounts:dos_pasos_activar")
        else:
            return None

        siguiente = request.get_full_path() if request.method == "GET" else "/"
        return redirect(f"{destino}?{urlencode({'next': siguiente})}")
