# core/checks.py
from django.conf import settings
from django.core.checks import Warning, register


@register()
def correo_configurado(app_configs, **kwargs):
    """Avisa si el sitio está en producción y los correos no saldrían."""
    if settings.DEBUG or settings.EMAIL_HOST:
        return []
    return [
        Warning(
            "No hay servidor de correo: los correos se muestran en la consola y no se envían.",
            hint="Define EMAIL_HOST y las demás variables EMAIL_* en .env.",
            id="core.W001",
        )
    ]
