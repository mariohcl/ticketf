# orders/services/datos.py
from django.db.models import CharField, F, Q, Value
from django.db.models.functions import Cast, Concat
from django.utils import timezone

from orders.models import Orden, Ticket


def evento_terminado(antes_de=None):
    """Filtro de órdenes cuyo evento ya pasó. Sin fechas, no se da por terminado."""
    antes_de = antes_de or timezone.localdate()
    return Q(evento__fecha_termino__lt=antes_de) | Q(
        evento__fecha_termino__isnull=True, evento__fecha_inicio__lt=antes_de
    )


def anonimizar_ordenes(ordenes) -> int:
    """Quita el correo del comprador y conserva los montos, que hacen falta para las cuentas."""
    ids = list(ordenes.exclude(comprador_email__endswith="@anonimo.invalid").values_list("id", flat=True))
    Ticket.objects.filter(orden_id__in=ids).update(asistente_email="", asistente_nombre="")
    return Orden.objects.filter(id__in=ids).update(
        comprador_nombre="", patente="",
        comprador_email=Concat(
            Value("orden-"), Cast(F("id"), CharField()), Value("@anonimo.invalid"), output_field=CharField()
        )
    )
