from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST
from django.contrib import messages
from accounts.auditoria import auditar
from accounts.utils import get_current_cuenta, require_role
from .models import Ticket, TicketActionLog
from django.shortcuts import render
from events.models import Evento
from .models import Orden
from .services.traspaso import reemplazar
from .utils import fecha_o_nada
from django.core.paginator import Paginator
from django.db.models import Q


@require_POST
@require_role("superadmin", "admin")
def ticket_cancel(request, ticket_id):
    cuenta = get_current_cuenta(request)
    t = get_object_or_404(Ticket, pk=ticket_id, evento__cuenta=cuenta)
    if t.estado == "anulado":
        messages.info(request, f"El ticket #{t.id} ya estaba anulado.")
        return redirect("orders:detail", pk=t.orden_id)
    t.estado = "anulado"
    t.save(update_fields=["estado"])
    TicketActionLog.objects.create(
        ticket=t, action="anular", performed_by=request.user, reason=request.POST.get("reason", "")
    )
    auditar(request, "Anuló un ticket", f"ticket #{t.id}, orden #{t.orden_id}")
    messages.success(request, f"Ticket #{t.id} anulado.")
    return redirect("orders:detail", pk=t.orden_id)

@require_POST
@require_role("superadmin", "admin")
def ticket_reissue(request, ticket_id):
    cuenta = get_current_cuenta(request)
    old = get_object_or_404(Ticket, pk=ticket_id, evento__cuenta=cuenta)

    new_t = reemplazar(old, accion="reemitir", motivo="Reemisión", usuario=request.user)
    if not new_t:
        messages.error(request, "Solo se reemiten tickets vigentes que no se han usado.")
        return redirect("orders:detail", pk=old.orden_id)

    auditar(request, "Reemitió un ticket", f"#{old.id} por #{new_t.id}, orden #{old.orden_id}")
    messages.success(request, f"Creado ticket de reemplazo #{new_t.id} para el #{old.id}.")
    return redirect("orders:detail", pk=old.orden_id)


@require_role("superadmin", "admin")
def asistentes(request, event_id):
    """Quiénes van al evento, con búsqueda."""
    evento = get_object_or_404(Evento, id=event_id, cuenta=get_current_cuenta(request))
    q = (request.GET.get("q") or "").strip()
    tickets = Ticket.objects.filter(evento=evento, orden__estado="pagada").exclude(estado="anulado")
    if q:
        tickets = tickets.filter(
            Q(asistente_nombre__icontains=q) | Q(asistente_email__icontains=q)
            | Q(orden__comprador_nombre__icontains=q) | Q(orden__comprador_email__icontains=q)
            | Q(orden__patente__icontains=q)
        )
    pagina = Paginator(tickets.select_related("tipo", "orden").order_by("id"), 50).get_page(request.GET.get("page"))
    return render(request, "orders/asistentes.html", {"evento": evento, "page_obj": pagina, "q": q})


@require_role("superadmin", "admin")
def orders_by_event(request, event_id):
    cuenta = get_current_cuenta(request)
    evento = get_object_or_404(Evento, id=event_id, cuenta=cuenta)

    qs = (
        Orden.objects
        .filter(cuenta=cuenta, evento=evento)
        .exclude(comprador_email="")
        .select_related("evento")
        .order_by("-created_at")
    )

    # -------- Filtros --------
    q = (request.GET.get("q") or "").strip()
    desde = fecha_o_nada(request.GET.get("desde"))
    hasta = fecha_o_nada(request.GET.get("hasta"))

    if q:
        qs = qs.filter(
            Q(id__icontains=q) |
            Q(comprador_email__icontains=q)
        )

    if desde:
        qs = qs.filter(created_at__date__gte=desde)
    if hasta:
        qs = qs.filter(created_at__date__lte=hasta)

    # -------- Paginación --------
    paginator = Paginator(qs, 20)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    contexto = {
        "evento": evento,
        "ordenes": page_obj.object_list,
        "page_obj": page_obj,
        "q": q,
        "desde": desde.isoformat() if desde else "",
        "hasta": hasta.isoformat() if hasta else "",
    }
    return render(request, "orders/list.html", contexto)
