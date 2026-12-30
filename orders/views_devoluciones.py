# orders/views_devoluciones.py
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from core.dinero import pesos
from accounts.auditoria import auditar
from accounts.utils import get_current_cuenta, require_role
from events.models import Evento
from .models import Devolucion, Orden
from .services.avisos import crear_aviso, enviar_pendientes
from .services.devoluciones import DevolucionError, cerrar, devolver

# Cada devolución es una llamada a Webpay: de a pocas, para no agotar el tiempo de la página
POR_TANDA = 10


def _avisar_resultado(request, d):
    if d.estado == "hecha":
        messages.success(request, f"Devolviste {pesos(d.monto)}. {d.detalle}")
    elif d.estado == "fallida":
        messages.error(request, f"Webpay no aceptó la devolución: {d.detalle}. Las entradas siguen vigentes.")
    else:
        messages.warning(request, f"No sabemos si se devolvió. {d.detalle}")


@require_POST
@require_role("superadmin", "admin")
def order_devolver(request, pk):
    """Devuelve las entradas marcadas, o todas las vigentes si no se marcó ninguna."""
    orden = get_object_or_404(Orden, pk=pk, cuenta=get_current_cuenta(request))
    motivo = request.POST.get("motivo", "").strip()[:255]
    marcados = [t for t in request.POST.getlist("tickets") if t.isdecimal()]
    vigentes = orden.tickets.filter(estado="disponible")
    tickets = list(vigentes.filter(pk__in=marcados) if marcados else vigentes)
    if not motivo:
        messages.error(request, "Escribe el motivo de la devolución.")
        return redirect("orders:detail", pk=orden.pk)
    try:
        d = devolver(orden, tickets, motivo, request.user)
    except DevolucionError as e:
        messages.error(request, str(e))
    else:
        auditar(request, "Pidió una devolución", f"orden #{orden.id}, {pesos(d.monto)}, {d.get_estado_display()}")
        _avisar_resultado(request, d)
    return redirect("orders:detail", pk=orden.pk)


@require_POST
@require_role("superadmin", "admin")
def devolucion_resolver(request, pk):
    """Cierra una devolución por revisar, después de mirar el portal de Transbank."""
    d = get_object_or_404(Devolucion, pk=pk, orden__cuenta=get_current_cuenta(request), estado="por_revisar")
    d.estado = "hecha" if request.POST.get("resultado") == "hecha" else "fallida"
    d.detalle = "Confirmada a mano" if d.estado == "hecha" else "Descartada a mano: no salió dinero"
    d.save(update_fields=["estado", "detalle"])
    if d.estado == "hecha":
        cerrar(d)
    auditar(request, "Revisó una devolución", f"orden #{d.orden_id}, {pesos(d.monto)}, {d.get_estado_display()}")
    return redirect("orders:detail", pk=d.orden_id)


def _por_devolver(evento):
    return (
        Orden.objects.filter(evento=evento, estado="pagada", tickets__estado="disponible")
        .exclude(devoluciones__estado__in=["por_revisar", "fallida"]).distinct().order_by("id")
    )


@require_role("superadmin", "admin")
def evento_avisos(request, event_id):
    """Avisar un cambio o una cancelación a todos los que tienen entradas, y devolver el dinero."""
    evento = get_object_or_404(Evento, pk=event_id, cuenta=get_current_cuenta(request))

    if request.method == "POST":
        accion = request.POST.get("accion")
        if accion == "avisar":
            asunto, mensaje = request.POST.get("asunto", "").strip(), request.POST.get("mensaje", "").strip()
            if not asunto or not mensaje:
                messages.error(request, "Escribe el asunto y el mensaje.")
            else:
                aviso = crear_aviso(evento, asunto, mensaje, request.user)
                auditar(request, "Avisó a los asistentes", f"evento #{evento.id}, {aviso.envios.count()} correos")
                enviar_pendientes(20)
        elif accion == "seguir":
            enviar_pendientes(20)
        elif accion == "devolver" and evento.estado == "cancelado":
            hechas = 0
            for orden in _por_devolver(evento)[:POR_TANDA]:
                try:
                    d = devolver(orden, list(orden.tickets.filter(estado="disponible")), "Evento cancelado", request.user)
                except DevolucionError:
                    continue
                hechas += d.estado == "hecha"
            auditar(request, "Devolvió por cancelación", f"evento #{evento.id}, {hechas} órdenes")
            messages.success(request, f"Devolviste {hechas} órdenes en esta tanda.")
        return redirect("orders:evento-avisos", event_id=evento.id)

    if evento.estado == "cancelado":
        asunto = f"Se canceló {evento.nombre}"
        mensaje = f"Lamentamos avisarte que {evento.nombre} se canceló.\n\nTe devolveremos lo que pagaste al mismo medio de pago."
    else:
        fecha = f"{evento.fecha_inicio:%d-%m-%Y}" if evento.fecha_inicio else "por confirmar"
        asunto = f"Cambios en {evento.nombre}"
        mensaje = (
            f"Hay cambios en {evento.nombre}.\n\nFecha: {fecha}\nLugar: {evento.ubicacion or 'por confirmar'}\n\n"
            "Tu entrada sigue siendo válida. Si no puedes asistir, contacta a la productora para pedir la devolución."
        )
    return render(request, "orders/evento_avisos.html", {
        "evento": evento, "asunto": asunto, "mensaje": mensaje,
        "avisos": evento.avisos.all(),
        "por_devolver": _por_devolver(evento).count(),
        "con_problemas": Orden.objects.filter(
            evento=evento, estado="pagada", devoluciones__estado__in=["por_revisar", "fallida"]
        ).distinct(),
    })
