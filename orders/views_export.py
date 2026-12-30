import csv
from django.http import StreamingHttpResponse
from django.utils.timezone import localtime
from django.shortcuts import get_object_or_404
from accounts.auditoria import auditar
from accounts.utils import get_current_cuenta, require_role
from events.models import Evento
from .models import Ticket

class _Eco:
    """csv.writer escribe aquí; cada fila se devuelve para enviarla de inmediato."""
    def write(self, valor):
        return valor


def _celda(valor):
    """Excel ejecuta como fórmula lo que parte así: el apóstrofo lo deja como texto."""
    texto = str(valor)
    return "'" + texto if texto.startswith(("=", "+", "-", "@", "\t", "\r")) else texto


@require_role("superadmin", "admin")
def export_event_tickets_csv(request, event_id):
    cuenta = get_current_cuenta(request)
    evento = get_object_or_404(Evento, pk=event_id, cuenta=cuenta)

    tickets = (
        Ticket.objects
        .filter(evento=evento, orden__estado__in=["pagada", "devuelta"])
        .select_related("orden", "tipo", "evento")
        .order_by("id")
    )

    auditar(request, "Exportó los asistentes", f"evento #{evento.id}")

    def generate():
        escritor = csv.writer(_Eco())
        yield "\ufeff"  # para que Excel muestre bien las tildes
        yield escritor.writerow([
            "ticket_id", "tipo_ticket", "comprador_email",
            "asistente_email", "estado", "used_at", "evento", "orden_id",
            "asistente_nombre", "precio", "patente"
        ])
        for t in tickets.iterator():
            yield escritor.writerow([_celda(v) for v in (
                t.id,
                t.tipo.nombre,
                t.orden.comprador_email or "",
                t.asistente_email or "",
                t.estado,
                localtime(t.used_at).isoformat() if t.used_at else "",
                t.evento.nombre,
                t.orden_id,
                t.asistente_nombre,
                t.precio,
                t.orden.patente if t.tipo.is_parking else "",
            )])

    resp = StreamingHttpResponse(generate(), content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="event_{evento.id}_tickets.csv"'
    return resp
