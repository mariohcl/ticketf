# core/webpay.py

from django.conf import settings
from transbank.webpay.webpay_plus.transaction import Transaction
from transbank.common.integration_api_keys import IntegrationApiKeys
from transbank.common.integration_commerce_codes import IntegrationCommerceCodes
from transbank.common.options import WebpayOptions
from transbank.common.integration_type import IntegrationType

# Segundos que se espera a Webpay. La librería trae 600: colgaría el sitio
ESPERA_MAXIMA = 30


def wb() -> Transaction:
    """
    Retorna una instancia de Transaction para el ambiente definido en WEBPAY_AMBIENTE.

    En integración, si no hay credenciales propias, usa las públicas de prueba que
    trae la librería de Transbank. En producción siempre usa las del comercio.
    """
    if settings.WEBPAY_AMBIENTE == "produccion":
        options = WebpayOptions(
            commerce_code=settings.WEBPAY_COMMERCE_CODE,
            api_key=settings.WEBPAY_API_KEY,
            integration_type=IntegrationType.LIVE,
        )
    else:
        options = WebpayOptions(
            commerce_code=settings.WEBPAY_COMMERCE_CODE or IntegrationCommerceCodes.WEBPAY_PLUS,
            api_key=settings.WEBPAY_API_KEY or IntegrationApiKeys.WEBPAY,
            integration_type=IntegrationType.TEST,
        )
    options.timeout = ESPERA_MAXIMA
    return Transaction(options)
