# core/middleware.py
import secrets

from django.conf import settings

# Webpay recibe al comprador después de enviar el formulario de compra
WEBPAY = "https://webpay3gint.transbank.cl https://webpay3g.transbank.cl"


class CabecerasSeguridadMiddleware:
    """
    Content Security Policy: el navegador solo ejecuta los scripts del sitio.
    Los que van dentro de una página necesitan nonce="{{ request.csp_nonce }}".
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.csp_nonce = secrets.token_urlsafe(16)
        response = self.get_response(request)

        # Las páginas de error de desarrollo de Django usan scripts propios
        if not (settings.DEBUG and response.status_code in (404, 500)):
            response.headers.setdefault("Content-Security-Policy", "; ".join([
                "default-src 'self'",
                f"script-src 'self' 'nonce-{request.csp_nonce}'",
                "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
                "font-src 'self' https://fonts.gstatic.com",
                "img-src 'self' data: blob: https://via.placeholder.com",
                "media-src 'self' blob:",
                f"form-action 'self' {WEBPAY}",
                "object-src 'none'",
                "base-uri 'none'",
                "frame-ancestors 'none'",
            ]))
        response.headers.setdefault("Permissions-Policy", "camera=(self), microphone=(), geolocation=()")
        return response
