from django.conf import settings


def sitio(request):
    return {"CORREO_CONTACTO": settings.CORREO_CONTACTO, "MESES_CONSERVAR": settings.MESES_CONSERVAR_DATOS}
