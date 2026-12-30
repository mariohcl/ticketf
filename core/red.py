# core/red.py
import ipaddress

from django.conf import settings


def ip_cliente(request):
    """
    La IP de quien hace la petición. Detrás de un proxy vale el último valor de
    X-Forwarded-For, que lo agrega ese proxy: los anteriores los escribe el visitante.
    """
    ip = request.META.get("REMOTE_ADDR", "")
    if settings.SECURE_PROXY_SSL_HEADER:
        ip = request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[-1].strip() or ip
    try:
        return str(ipaddress.ip_address(ip))
    except ValueError:
        return None
