# orders/views_puerta.py
"""Todo lo que se usa en la puerta. Es lo único que ve el staff, así que no muestra ventas ni correos."""
import uuid

from django import forms
from django.contrib import messages
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from accounts.auditoria import auditar
from accounts.limites import limitar
from accounts.models import UsuarioRol
from accounts.utils import get_current_cuenta, require_role, tiene_rol
from core.red import ip_cliente
from events.models import Evento
from .models import AccessPoint, AccessRole, Ticket, ValidationLog
from .services.acceso import dia_de_acceso, registrar_ingreso


def puertas_de(request):
    """Las puertas donde puede validar. El staff, solo en las que le asignaron."""
    puertas = AccessPoint.objects.filter(cuenta=get_current_cuenta(request), activo=True)
    if tiene_rol(request, "superadmin", "admin"):
        return puertas
    return puertas.filter(roles__usuario=request.user, roles__activo=True)


def _sin_permiso(request):
    # La pantalla del validador espera JSON, no una redirección
    if not tiene_rol(request, "superadmin", "admin", "staff"):
        return JsonResponse({"ok": False, "error": "NO_ACCESS"}, status=403)
    return None


def _eventos_en_curso(cuenta):
    hoy = dia_de_acceso()
    return Evento.objects.filter(cuenta=cuenta, estado__in=["activo", "inactivo"]).filter(
        Q(fecha_inicio=None) | Q(fecha_inicio__lte=hoy, fecha_termino__gte=hoy)
        | Q(fecha_inicio=hoy, fecha_termino=None)
    )


@require_role("superadmin", "admin", "staff")
def validator_page(request):
    """
    Página de validación con autofocus. El input recibe el código del QR (uuid).
    Envía POST a /orders/validate/<code>/ y muestra el resultado sin recargar.
    """
    return render(request, "orders/validator.html", {
        "puertas": puertas_de(request),
        "hay_puertas": AccessPoint.objects.filter(cuenta=get_current_cuenta(request), activo=True).exists(),
    })


def _uuid(valor):
    try:
        return uuid.UUID(str(valor))
    except ValueError:
        return None


@require_http_methods(["POST"])
@limitar("validar", 120, 1, por="usuario", json=True)
def validate_ticket(request, code):
    """Valida el código leído del QR."""
    codigo = _uuid(code)
    return _sin_permiso(request) or _ingresar(request, Q(code=codigo) if codigo else None)


@require_http_methods(["POST"])
@limitar("validar", 120, 1, por="usuario", json=True)
def validate_manual(request, ticket_id):
    """Ingreso de alguien encontrado en la búsqueda, cuando su QR no se lee."""
    return _sin_permiso(request) or _ingresar(request, Q(pk=ticket_id), manual=True)


def _ingresar(request, filtro, manual=False):
    cuenta = get_current_cuenta(request)
    puerta = None

    def registrar(result, ticket=None, note=""):
        ValidationLog.objects.create(
            cuenta=cuenta, ticket=ticket, evento=ticket.evento if ticket else None, access_point=puerta,
            result=result, note=" ".join(n for n in ("MANUAL" if manual else "", note) if n), usuario=request.user,
            ip=ip_cliente(request), user_agent=request.META.get("HTTP_USER_AGENT", ""),
        )

    # Con puertas configuradas hay que estar en una propia
    if AccessPoint.objects.filter(cuenta=cuenta, activo=True).exists():
        elegida = request.POST.get("puerta", "")
        puerta = puertas_de(request).filter(pk=elegida).first() if elegida.isdecimal() else None
        if not puerta:
            return JsonResponse({"ok": False, "error": "NO_GATE"}, status=403)

    t = Ticket.objects.select_related("evento", "tipo", "orden").filter(filtro).first() if filtro else None

    if not t:
        registrar("NOT_FOUND", note="TICKET_NOT_FOUND")
        return JsonResponse({"ok": False, "error": "TICKET_NOT_FOUND"}, status=404)

    # Es de otra productora: no se entrega ningún dato del ticket
    if t.evento.cuenta_id != cuenta.id:
        registrar("DENIED", t, "ACCOUNT_MISMATCH")
        return JsonResponse({"ok": False, "error": "ACCOUNT_MISMATCH"}, status=403)

    datos = {
        "tipo": t.tipo.nombre, "evento": t.evento.nombre, "nombre": t.asistente_nombre, "vip": t.tipo.is_vip,
        "patente": t.orden.patente if t.tipo.is_parking else "",
    }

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

    registrar("OK", t, "REENTRY" if t.ingresos > 1 else "")
    return JsonResponse({"ok": True, "code": str(t.code), "ingresos": t.ingresos, **datos})


@require_GET
def contador(request):
    """Cuántas personas han entrado hoy a cada evento en curso."""
    if (error := _sin_permiso(request)):
        return error
    eventos = _eventos_en_curso(get_current_cuenta(request)).annotate(
        esperados=Count("tickets", filter=~Q(tickets__estado="anulado") & Q(
            tickets__orden__estado="pagada", tickets__tipo__is_parking=False
        )),
        ingresados=Count("tickets", filter=Q(
            tickets__estado="quemado", tickets__orden__estado="pagada", tickets__tipo__is_parking=False
        )),
    )
    return JsonResponse({"eventos": [
        {"nombre": e.nombre, "ingresados": e.ingresados, "esperados": e.esperados, "aforo": e.cupo} for e in eventos
    ]})


def _tapar(correo):
    """an***@correo.cl: alcanza para confirmar con la persona, no para copiarlo."""
    usuario, _, dominio = correo.partition("@")
    return f"{usuario[:2]}***@{dominio}" if dominio else ""


@require_GET
def buscar_asistente(request):
    """Busca por nombre, correo o número de orden en los eventos en curso."""
    if (error := _sin_permiso(request)):
        return error
    q = request.GET.get("q", "").strip().lstrip("#")
    if len(q) < 3 and not q.isdecimal():
        return JsonResponse({"tickets": []})

    filtro = Q(asistente_nombre__icontains=q) | Q(asistente_email__icontains=q) | Q(
        orden__comprador_nombre__icontains=q
    ) | Q(orden__comprador_email__icontains=q)
    if q.isdecimal() and len(q) < 10:
        filtro |= Q(orden_id=int(q))
    tickets = Ticket.objects.filter(
        filtro, evento__in=_eventos_en_curso(get_current_cuenta(request)), orden__estado="pagada"
    ).exclude(estado="anulado").select_related("tipo", "orden", "evento").order_by("orden_id", "id")[:15]
    return JsonResponse({"tickets": [
        {
            "id": t.id, "nombre": t.asistente_nombre or t.orden.comprador_nombre or "Sin nombre",
            "correo": _tapar(t.asistente_email or t.orden.comprador_email),
            "tipo": t.tipo.nombre, "evento": t.evento.nombre, "orden": t.orden_id, "entro": t.estado == "quemado",
        }
        for t in tickets
    ]})


# ---------- Configuración de puertas (admin) ----------
class PuertaForm(forms.ModelForm):
    class Meta:
        model = AccessPoint
        fields = ["nombre"]


@require_role("superadmin", "admin")
def puertas(request):
    cuenta = get_current_cuenta(request)
    staff = UsuarioRol.objects.filter(cuenta=cuenta, rol="staff", activo=True).select_related("usuario")

    if request.method == "POST":
        form = PuertaForm(request.POST)
        if form.is_valid():
            nombre = form.cleaned_data["nombre"].strip()
            puerta, nueva = AccessPoint.objects.get_or_create(cuenta=cuenta, nombre=nombre)
            if not puerta.activo:
                puerta.activo = nueva = True
                puerta.save(update_fields=["activo"])
            if nueva:
                auditar(request, "Creó una puerta", nombre)
                messages.success(request, f"Agregaste «{nombre}». Elige quién valida ahí.")
            else:
                messages.info(request, f"«{nombre}» ya existe.")
        else:
            messages.error(request, "Escribe un nombre de hasta 80 letras.")
        return redirect("orders:puertas")

    lista = list(AccessPoint.objects.filter(cuenta=cuenta, activo=True).prefetch_related("roles"))
    for p in lista:
        p.asignados = {r.usuario_id for r in p.roles.all() if r.activo}
    return render(request, "orders/puertas.html", {"cuenta": cuenta, "puertas": lista, "staff": staff})


@require_POST
@require_role("superadmin", "admin")
def puerta_editar(request, pk):
    """Guarda quién valida en una puerta, o la quita."""
    cuenta = get_current_cuenta(request)
    puerta = get_object_or_404(AccessPoint, pk=pk, cuenta=cuenta)
    if request.POST.get("accion") == "quitar":
        puerta.activo = False
        puerta.save(update_fields=["activo"])
        auditar(request, "Quitó una puerta", puerta.nombre)
    else:
        validos = UsuarioRol.objects.filter(cuenta=cuenta, rol="staff", activo=True).values_list("usuario_id", flat=True)
        elegidos = {u for u in validos if str(u) in request.POST.getlist("staff")}
        puerta.roles.exclude(usuario__in=elegidos).delete()
        for u in elegidos:
            AccessRole.objects.update_or_create(usuario_id=u, access_point=puerta, defaults={"activo": True})
        auditar(request, "Cambió el equipo de una puerta", puerta.nombre)
        messages.success(request, f"Guardamos el equipo de «{puerta.nombre}».")
    return redirect("orders:puertas")
