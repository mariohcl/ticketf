# Python estándar
from io import BytesIO
import qrcode

# Django core
from django.shortcuts import render, redirect, get_object_or_404
from django.http import HttpResponse
from django.contrib.auth.decorators import login_required

# Apps del proyecto
from core.dinero import pesos
from accounts.auditoria import auditar
from accounts.utils import get_current_cuenta, require_role
from events.models import Evento
from tickets.models import TipoTicket
from .forms import CorreoForm
from .models import Orden, Ticket
from .services.checkout import CompraError, crear_orden_pendiente, finalizar_pago_y_generar_codigo
from .services.correo import enviar_confirmacion
from .utils import fecha_o_nada
from django.http import Http404
from django.template.loader import render_to_string
from xhtml2pdf import pisa
import io, base64
from django.contrib import messages

from django.core.paginator import Paginator
from django.db.models import Q



# Tickets de un mismo tipo que se pueden generar de una vez desde el panel
MAX_POR_TIPO_PANEL = 20


@require_role("superadmin", "admin")
def order_list(request):
    cuenta = get_current_cuenta(request)

    # queryset base: órdenes de la cuenta
    qs = (
        Orden.objects
        .filter(cuenta=cuenta)
        .exclude(comprador_email="")  # reservas abandonadas antes de dar los datos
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
            Q(evento__nombre__icontains=q) |
            Q(comprador_email__icontains=q)
        )

    if desde:
        qs = qs.filter(created_at__date__gte=desde)
    if hasta:
        qs = qs.filter(created_at__date__lte=hasta)

    # -------- Paginación --------
    paginator = Paginator(qs, 20)  # 20 órdenes por página
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    contexto = {
        "ordenes": page_obj.object_list,
        "page_obj": page_obj,
        "q": q,
        "desde": desde.isoformat() if desde else "",
        "hasta": hasta.isoformat() if hasta else "",
        "evento": None,  # para que el template pueda usarlo opcionalmente
    }
    return render(request, "orders/list.html", contexto)




@require_role("superadmin", "admin")
def order_create(request):
    cuenta = get_current_cuenta(request)
    eventos = Evento.objects.filter(cuenta=cuenta)

    if request.method == "POST":
        evento_id = request.POST.get("evento") or ""
        if not evento_id.isdecimal():
            messages.error(request, "Selecciona un evento.")
            return redirect("orders:create")
        evento = get_object_or_404(Evento, id=evento_id, cuenta=cuenta)
        form = CorreoForm(request.POST)
        tipos = TipoTicket.objects.filter(evento=evento, activo=True)

        items = []
        for tipo in tipos:
            texto = (request.POST.get(f"cantidad_{tipo.id}") or "0").strip()
            if not texto.isdecimal() or len(texto) > 4 or int(texto) > MAX_POR_TIPO_PANEL:
                messages.error(
                    request, f"La cantidad de «{tipo.nombre}» debe estar entre 0 y {MAX_POR_TIPO_PANEL}."
                )
                return redirect("orders:create")
            items.append({"tipo_ticket_id": tipo.id, "cantidad": int(texto)})

        if not form.is_valid():
            messages.error(request, "Ingresa un correo válido.")
            return redirect("orders:create")

        cortesia = request.POST.get("cortesia") == "on"
        try:
            orden = crear_orden_pendiente(
                evento=evento, items=items, comprador_email=form.cleaned_data["email"].lower(),
                comprador_nombre=" ".join(request.POST.get("nombre", "").split())[:150],
                desde_panel=True, cortesia=cortesia, creada_por=request.user,
            )
        except CompraError as e:
            messages.error(request, str(e))
            return redirect("orders:create")
        finalizar_pago_y_generar_codigo(orden, medio_pago="cortesia" if cortesia else "manual")
        if request.POST.get("enviar") == "on":
            enviar_confirmacion(orden, request)

        auditar(request, "Regaló cortesías" if cortesia else "Creó una orden en el panel", f"orden #{orden.id}, {pesos(orden.total)}")
        messages.success(request, f"{orden.tickets.count()} tickets generados.")
        return redirect("orders:detail", pk=orden.id)

    return render(request, "orders/create.html", {"eventos": eventos})


@require_role("superadmin", "admin")
def order_detail(request, pk):
    cuenta = get_current_cuenta(request)
    orden = get_object_or_404(Orden, pk=pk, cuenta=cuenta)
    tickets = orden.tickets.select_related("tipo", "evento").all()

    total = tickets.count()
    usados = tickets.filter(estado="quemado").count()
    disponibles = tickets.filter(estado="disponible").count()

    resumen = {
        "total": total,
        "usados": usados,
        "disponibles": disponibles,
        "por_enviar": tickets.exclude(estado="anulado").count(),
    }

    return render(request, "orders/detail.html", {
        "orden": orden,
        "tickets": tickets,
        "resumen": resumen,
        "devoluciones": orden.devoluciones.prefetch_related("tickets"),
    })


# ---------- QR ----------
def ticket_qr(request, code):
    ticket = Ticket.objects.filter(code=code).first()
    if not ticket:
        return HttpResponse(status=404)
    img = qrcode.make(str(code))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return HttpResponse(buf.getvalue(), content_type="image/png")


def _qr_data_url(data: str) -> str:
    img = qrcode.make(data)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"

def ticket_pdf_by_code(request, code):
    ticket = get_object_or_404(Ticket, code=code)

    context = {
        "ticket": ticket,
        "qr_data_url": _qr_data_url(str(ticket.code)),
    }
    html = render_to_string("orders/ticket_pdf.html", context)

    result = io.BytesIO()
    pisa.CreatePDF(io.StringIO(html), dest=result)
    pdf = result.getvalue()

    resp = HttpResponse(pdf, content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="ticket_{ticket.id}.pdf"'
    return resp

@login_required
def ticket_pdf_by_user(request, code):
    ticket = get_object_or_404(Ticket, code=code)

    # Seguridad: el ticket debe pertenecer al usuario logeado
    if not ticket.es_de(request.user):
        raise Http404("No tienes acceso a este ticket.")

    # Reutilizamos tu generador de PDF REAL
    return ticket_pdf_by_code(request, code)