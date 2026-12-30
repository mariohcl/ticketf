# Python estándar
from io import BytesIO
import uuid
import qrcode

# Django core
from django import forms
from django.forms import IntegerField
from django.shortcuts import render, redirect, get_object_or_404
from django.http import HttpResponse, JsonResponse
from django.views.decorators.http import require_http_methods
from django.contrib.auth.decorators import login_required

# Apps del proyecto
from accounts.auditoria import auditar
from accounts.limites import limitar
from core.red import ip_cliente
from accounts.utils import get_current_cuenta, require_role, tiene_rol
from events.models import Evento
from tickets.models import TipoTicket
from .forms import CompradorForm
from .models import Orden, OrdenItem, Ticket, ValidationLog
from .services.acceso import registrar_ingreso
from .services.checkout import finalizar_pago_y_generar_codigo
from .utils import fecha_o_nada
from django.http import HttpResponse, Http404
from django.template.loader import render_to_string
from xhtml2pdf import pisa
import io, base64, qrcode
from django.contrib import messages
from django.db import transaction

from django.core.paginator import Paginator
from django.db.models import Q



# ---------- FORMULARIO ----------
class OrderForm(forms.Form):
    evento = forms.ModelChoiceField(queryset=Evento.objects.none(), label="Evento")
    tipo = forms.ModelChoiceField(queryset=TipoTicket.objects.none(), label="Tipo de ticket")
    cantidad = IntegerField(min_value=1, max_value=50, initial=1, label="Cantidad")
    comprador_email = forms.EmailField(label="Email comprador")

    def __init__(self, cuenta, *args, **kwargs):
        """
        - Carga eventos de la cuenta.
        - Cuando eliges un evento, recarga el formulario (GET) para poblar 'tipo'.
        """
        super().__init__(*args, **kwargs)

        # 1) Eventos de la cuenta
        self.fields["evento"].queryset = Evento.objects.filter(cuenta=cuenta)

        # 2) Al cambiar evento, recargar como GET para poblar 'tipo'
        self.fields["evento"].widget.attrs.update({
            "onchange": "this.form.method='get'; this.form.submit();"
        })

        # 3) Detectar evento seleccionado (desde GET o desde el POST)
        ev_id = (self.data.get("evento")
                 or self.initial.get("evento")
                 or kwargs.get("initial", {}).get("evento"))

        evento_seleccionado = (
            Evento.objects.filter(pk=ev_id, cuenta=cuenta).first()
            if ev_id else None
        )

        # 4) Poblar tipos según evento (o vacío si aún no hay evento)
        self.fields["tipo"].queryset = (
            TipoTicket.objects.filter(evento=evento_seleccionado)
            if evento_seleccionado else TipoTicket.objects.none()
        )


# Tickets de un mismo tipo que se pueden generar de una vez desde el panel
MAX_POR_TIPO_PANEL = 20


@require_role("superadmin", "admin")
def order_list(request):
    cuenta = get_current_cuenta(request)

    # queryset base: órdenes de la cuenta
    qs = (
        Orden.objects
        .filter(cuenta=cuenta)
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
        form = CompradorForm(request.POST)
        tipos = TipoTicket.objects.filter(evento=evento, activo=True)

        cantidades = []
        for tipo in tipos:
            texto = (request.POST.get(f"cantidad_{tipo.id}") or "0").strip()
            if not texto.isdecimal() or len(texto) > 4 or int(texto) > MAX_POR_TIPO_PANEL:
                messages.error(
                    request, f"La cantidad de «{tipo.nombre}» debe estar entre 0 y {MAX_POR_TIPO_PANEL}."
                )
                return redirect("orders:create")
            if int(texto):
                cantidades.append((tipo, int(texto)))

        if not form.is_valid():
            messages.error(request, "Ingresa un correo válido.")
            return redirect("orders:create")
        if not cantidades:
            messages.error(request, "Elige al menos un ticket.")
            return redirect("orders:create")

        with transaction.atomic():
            subtotal = sum(tipo.precio_venta * n for tipo, n in cantidades)
            orden = Orden.objects.create(
                cuenta=cuenta, evento=evento, comprador_email=form.cleaned_data["email"].lower(),
                subtotal=subtotal, total=subtotal,
            )
            for tipo, n in cantidades:
                OrdenItem.objects.create(
                    orden=orden, tipo=tipo, cantidad=n, precio_unitario=tipo.precio_venta
                )
            finalizar_pago_y_generar_codigo(orden, medio_pago="manual")

        auditar(request, "Creó una orden en el panel", f"orden #{orden.id}, ${orden.total}")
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
    }

    return render(request, "orders/detail.html", {
        "orden": orden,
        "tickets": tickets,
        "resumen": resumen,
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


# ---------- VALIDACIÓN ----------
def _uuid(valor):
    try:
        return uuid.UUID(valor)
    except ValueError:
        return None


@require_http_methods(["POST"])
@limitar("validar", 120, 1, por="usuario", json=True)
def validate_ticket(request, code):
    # La pantalla del validador espera JSON, no una redirección
    if not tiene_rol(request, "superadmin", "admin", "staff"):
        return JsonResponse({"ok": False, "error": "NO_ACCESS"}, status=403)

    cuenta = get_current_cuenta(request)

    def registrar(result, ticket=None, note=""):
        ValidationLog.objects.create(
            cuenta=cuenta, ticket=ticket, evento=ticket.evento if ticket else None,
            result=result, note=note, usuario=request.user,
            ip=ip_cliente(request), user_agent=request.META.get('HTTP_USER_AGENT', ''),
        )

    codigo = _uuid(code)
    t = Ticket.objects.select_related("evento", "tipo", "orden").filter(code=codigo).first() if codigo else None

    if not t:
        registrar('NOT_FOUND', note='TICKET_NOT_FOUND')
        return JsonResponse({"ok": False, "error": "TICKET_NOT_FOUND"}, status=404)

    # Es de otra productora: no se entrega ningún dato del ticket
    if t.evento.cuenta_id != cuenta.id:
        registrar('DENIED', t, 'ACCOUNT_MISMATCH')
        return JsonResponse({"ok": False, "error": "ACCOUNT_MISMATCH"}, status=403)

    datos = {"tipo": t.tipo.nombre, "evento": t.evento.nombre}

    motivo = registrar_ingreso(t)
    if motivo:
        resultado = motivo if motivo in ("CANCELLED", "ALREADY_USED") else "DENIED"
        registrar(resultado, t, motivo)
        return JsonResponse(
            {
                "ok": False, "error": motivo, "used_at": t.ultimo_ingreso or t.used_at,
                "valid_day": t.tipo.valid_day or t.evento.fecha_inicio, **datos,
            },
            status=409,
        )

    registrar('OK', t, 'REENTRY' if t.ingresos > 1 else '')
    return JsonResponse({"ok": True, "code": str(t.code), "ingresos": t.ingresos, **datos})


@require_role("superadmin", "admin", "staff")
def validator_page(request):
    """
    Página de validación con autofocus. El input recibe el código del QR (uuid).
    Envía POST a /orders/validate/<code>/ y muestra el resultado sin recargar.
    """
    return render(request, "orders/validator.html")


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