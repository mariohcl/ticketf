from django.shortcuts import render, redirect, get_object_or_404
from django import forms
from django.contrib import messages
from django.db.models import ProtectedError
from accounts.utils import get_current_cuenta, require_role
from events.models import Evento
from .models import TipoTicket
from django.http import JsonResponse
from django.views.decorators.http import require_GET

class TipoForm(forms.ModelForm):
    class Meta:
        model = TipoTicket
        fields = ["nombre","precio","access_policy","reentry_rule","includes_congress","is_vip","is_free","valid_day","is_parking","activo"]

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("valid_day") and cleaned.get("access_policy") != "un_dia":
            self.add_error("valid_day", "Solo se usa en tickets de un día. Déjalo vacío.")
        return cleaned

def _evento_del_tenant(request, event_id):
    cuenta = get_current_cuenta(request)
    return get_object_or_404(Evento, pk=event_id, cuenta=cuenta)

@require_role("admin","staff")
def type_list(request, event_id):
    evento = _evento_del_tenant(request, event_id)
    return render(request, "tickets/list.html", {"evento": evento, "tipos": evento.tipos.all()})

@require_role("admin","staff")
def type_create(request, event_id):
    evento = _evento_del_tenant(request, event_id)
    form = TipoForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        t = form.save(commit=False); t.evento = evento; t.save()
        return redirect("tickets:list", event_id=evento.id)
    return render(request, "tickets/form.html", {"form": form, "evento": evento, "title": "Crear tipo"})

@require_role("admin","staff")
def type_edit(request, event_id, pk):
    evento = _evento_del_tenant(request, event_id)
    obj = get_object_or_404(TipoTicket, pk=pk, evento=evento)
    form = TipoForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        form.save(); return redirect("tickets:list", event_id=evento.id)
    return render(request, "tickets/form.html", {"form": form, "evento": evento, "title": "Editar tipo"})

@require_role("admin","staff")
def type_delete(request, event_id, pk):
    evento = _evento_del_tenant(request, event_id)
    obj = get_object_or_404(TipoTicket, pk=pk, evento=evento)
    if request.method == "POST":
        if request.POST.get("accion") == "desactivar":
            obj.activo = False
            obj.save(update_fields=["activo"])
            messages.success(request, f"«{obj.nombre}» ya no está a la venta.")
            return redirect("tickets:list", event_id=evento.id)
        try:
            obj.delete()
        except ProtectedError:
            messages.error(request, "Este tipo de ticket tiene ventas y no se puede eliminar.")
            return redirect("tickets:delete", event_id=evento.id, pk=obj.pk)
        return redirect("tickets:list", event_id=evento.id)
    return render(request, "tickets/delete_confirm.html", {"obj": obj, "evento": evento})

@require_GET
@require_role("admin","staff")
def tipos_json(request, event_id):
    cuenta = get_current_cuenta(request)
    evento = get_object_or_404(Evento, pk=event_id, cuenta=cuenta)
    data = [{"id": t.id, "nombre": t.nombre} for t in evento.tipos.filter(activo=True)]
    return JsonResponse(data, safe=False)