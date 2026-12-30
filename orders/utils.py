import base64
import io

import qrcode
from django.utils.dateparse import parse_date


def fecha_o_nada(texto):
    """Lee una fecha AAAA-MM-DD. Si falta o está mal escrita, se ignora."""
    try:
        return parse_date(texto or "")
    except ValueError:
        return None


def qr_data_url(datos: str) -> str:
    buf = io.BytesIO()
    qrcode.make(datos).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
