# orders/views_reports.py
import io
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.db.models import Count
from django.utils import timezone
from xhtml2pdf import pisa

from accounts.utils import get_current_cuenta, require_role
from events.models import Evento
from .models import Orden, Ticket
from .views_analytics import resumen_tickets

from django.db.models import Sum
from django.shortcuts import get_object_or_404, render


@require_role("superadmin", "admin", "staff")
def event_report_pdf(request, event_id):
    cuenta = get_current_cuenta(request)
    evento = get_object_or_404(Evento, pk=event_id, cuenta=cuenta)

    tickets = Ticket.objects.filter(evento=evento)

    contexto = {
        "evento": evento,
        "ahora": timezone.localtime(),
        **resumen_tickets(tickets),
    }

    html = render_to_string("orders/event_report.html", contexto)
    out = io.BytesIO()
    pisa.CreatePDF(io.StringIO(html), dest=out)
    pdf = out.getvalue()

    resp = HttpResponse(pdf, content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="reporte_evento_{evento.id}.pdf"'
    return resp


@require_role("superadmin", "admin", "staff")
def event_financial_report(request, event_id):
    """
    Reporte financiero por evento:
    - Total $ por tipo de ticket
    - Total $ estacionamiento vs otros
    - Totales brutos, descuentos y neto, con los precios que se cobraron
    - Cantidades de tickets y porcentajes
    """
    cuenta = get_current_cuenta(request)
    evento = get_object_or_404(Evento, id=event_id, cuenta=cuenta)

    # Tickets del evento, excluyendo anulados
    tickets = (
        Ticket.objects
        .select_related("tipo")
        .filter(evento=evento)
        .exclude(estado="anulado")
    )

    # Totales de monto
    total_bruto = tickets.aggregate(
        total=Sum("precio")
    )["total"] or 0

    total_parking = tickets.filter(tipo__is_parking=True).aggregate(
        total=Sum("precio")
    )["total"] or 0

    total_no_parking = total_bruto - total_parking

    # Cantidades de tickets
    total_tickets = tickets.count()
    parking_tickets = tickets.filter(tipo__is_parking=True).count()
    no_parking_tickets = total_tickets - parking_tickets

    # Porcentajes (por monto y por cantidad)
    if total_bruto > 0:
        parking_pct_amount = round(total_parking * 100 / total_bruto, 1)
    else:
        parking_pct_amount = 0.0

    if total_tickets > 0:
        parking_pct_count = round(parking_tickets * 100 / total_tickets, 1)
    else:
        parking_pct_count = 0.0

    # Totales por tipo de ticket (incluye precio unitario)
    totales_por_tipo = (
        tickets.values("tipo__nombre", "tipo__is_parking", "precio")
        .annotate(
            cantidad=Count("id"),
            monto=Sum("precio"),
        )
        .order_by("tipo__nombre", "precio")
    )

    # Descuentos de las órdenes que siguen teniendo tickets vigentes
    descuentos_totales = Orden.objects.filter(
        id__in=tickets.values("orden_id")
    ).aggregate(total=Sum("descuento"))["total"] or 0
    total_neto = total_bruto - descuentos_totales

    contexto = {
        "evento": evento,
        "total_bruto": total_bruto,
        "total_parking": total_parking,
        "total_no_parking": total_no_parking,
        "descuentos_totales": descuentos_totales,
        "total_neto": total_neto,
        "totales_por_tipo": totales_por_tipo,

        # nuevas métricas
        "total_tickets": total_tickets,
        "parking_tickets": parking_tickets,
        "no_parking_tickets": no_parking_tickets,
        "parking_pct_amount": parking_pct_amount,
        "parking_pct_count": parking_pct_count,
    }

    return render(request, "orders/event_financial_report.html", contexto)