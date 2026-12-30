# accounts/dos_pasos.py
"""
Códigos de 6 dígitos que cambian cada 30 segundos (TOTP, RFC 6238), compatibles con
Google Authenticator, Microsoft Authenticator, Authy y similares.
"""
import base64
import hmac
import secrets
import struct
import time
from urllib.parse import quote

from django.conf import settings
from django.db import transaction
from django.utils.crypto import constant_time_compare, salted_hmac

from .models import DosPasos, UsuarioRol

SEGUNDOS = 30


def nuevo_secreto() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def codigo_en(secreto: str, paso: int) -> str:
    resumen = hmac.digest(base64.b32decode(secreto), struct.pack(">Q", paso), "sha1")
    i = resumen[-1] & 0x0F
    numero = struct.unpack(">I", resumen[i:i + 4])[0] & 0x7FFFFFFF
    return f"{numero % 1_000_000:06d}"


def enlace_app(user, secreto: str) -> str:
    etiqueta = quote(f"Ticket-F:{user.email}")
    return f"otpauth://totp/{etiqueta}?secret={secreto}&issuer=Ticket-F"


def codigo_correcto(dispositivo, codigo) -> bool:
    """Acepta el código actual y el de 30 segundos antes o después. Cada uno sirve una vez."""
    codigo = "".join(str(codigo or "").split())
    ahora = int(time.time()) // SEGUNDOS
    for paso in (ahora - 1, ahora, ahora + 1):
        if constant_time_compare(codigo_en(dispositivo.secreto, paso), codigo):
            return bool(
                DosPasos.objects.filter(pk=dispositivo.pk, ultimo_paso__lt=paso).update(ultimo_paso=paso)
            )
    return False


def _resumen(codigo) -> str:
    limpio = "".join(c for c in str(codigo).lower() if c.isalnum())
    return salted_hmac("dos-pasos-respaldo", limpio, algorithm="sha256").hexdigest()


def crear_respaldos(dispositivo) -> list:
    codigos = ["-".join(secrets.token_hex(2) for _ in range(3)) for _ in range(8)]
    dispositivo.respaldos = [_resumen(c) for c in codigos]
    dispositivo.save(update_fields=["respaldos"])
    return codigos


@transaction.atomic
def usar_respaldo(dispositivo, codigo) -> bool:
    d = DosPasos.objects.select_for_update().get(pk=dispositivo.pk)
    resumen = _resumen(codigo)
    if resumen not in d.respaldos:
        return False
    d.respaldos.remove(resumen)
    d.save(update_fields=["respaldos"])
    return True


def debe_usarlos(user) -> bool:
    """Obligatorio para quienes administran, si el sitio lo exige."""
    if not settings.DOS_PASOS_OBLIGATORIO:
        return False
    return user.is_superuser or UsuarioRol.objects.filter(
        usuario=user, activo=True, rol__in=["superadmin", "admin"]
    ).exists()
