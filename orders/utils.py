from django.utils.dateparse import parse_date


def fecha_o_nada(texto):
    """Lee una fecha AAAA-MM-DD. Si falta o está mal escrita, se ignora."""
    try:
        return parse_date(texto or "")
    except ValueError:
        return None
