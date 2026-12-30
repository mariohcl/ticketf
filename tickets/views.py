from django.shortcuts import render, redirect, get_object_or_404
from django import forms
from django.contrib import messages
from django.db.models import ProtectedError
from core.dinero import pesos
from accounts.auditoria import auditar
from accounts.utils import get_current_cuenta, require_role
from events.models import Evento
from .models import EtapaPrecio, TipoTicket
from django.http import JsonResponse
from django.views.decorators.http import require_GET

class FechaHora(forms.DateTimeInput):
    def __init__(self):
        super().__init__(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")


EtapasFormSet = forms.inlineformset_factory(
    TipoTicket, EtapaPrecio, fields=["nombre", "precio", "hasta", "cupo", "posicion"],
    widgets={"hasta": FechaHora()}, extra=2, max_num=6,
)


class TipoForm(forms.ModelForm):
    precio = forms.IntegerField(label="Precio en pesos", min_value=0, max_value=99_999_999)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["precio"] = int(self.instance.precio)

    class Meta:
        model = TipoTicket
        fields = ["nombre","precio","access_policy","reentry_rule","includes_congress","is_vip","is_free","valid_day","is_parking","activo",
                  "cupo","venta_desde","venta_hasta","min_por_orden","maximo_por_orden"]
        labels = {
            "access_policy": "Sirve para", "reentry_rule": "Cuántas veces puede entrar",
            "includes_congress": "Incluye congreso", "is_vip": "Es VIP", "is_free": "Es gratis",
            "valid_day": "Día en que sirve", "is_parking": "Es estacionamiento", "activo": "A la venta",
        }
        help_texts = {
            "valid_day": "Solo para tickets de un día. Vacío: cualquier día del evento, a elección de la persona.",
        }
        widgets = {"venta_desde": FechaHora(), "venta_hasta": FechaHora(), "valid_day": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("valid_day") and cleaned.get("access_policy") != "un_dia":
            self.add_error("valid_day", "Solo se usa en tickets de un día. Déjalo vacío.")
        desde, hasta = cleaned.get("venta_desde"), cleaned.get("venta_hasta")
        if desde and hasta and hasta <= desde:
            self.add_error("venta_hasta", "La venta debe terminar después de comenzar.")
        if not cleaned.get("is_parking") and (cleaned.get("min_por_orden") or 1) > (cleaned.get("maximo_por_orden") or 1):
            self.add_error("maximo_por_orden", "El máximo no puede ser menor que el mínimo.")
        return cleaned

def _evento_del_tenant(request, event_id):
    cuenta = get_current_cuenta(request)
    return get_object_or_404(Evento, pk=event_id, cuenta=cuenta)

@require_role("superadmin", "admin")
def type_list(request, event_id):
    evento = _evento_del_tenant(request, event_id)
    return render(request, "tickets/list.html", {"evento": evento, "tipos": evento.tipos.all()})

@require_role("superadmin", "admin")
def type_create(request, event_id):
    evento = _evento_del_tenant(request, event_id)
    form = TipoForm(request.POST or None)
    etapas = EtapasFormSet(request.POST or None, prefix="etapas")
    if request.method == "POST" and form.is_valid() and etapas.is_valid():
        t = form.save(commit=False); t.evento = evento; t.save()
        etapas.instance = t
        etapas.save()
        auditar(request, "Creó un tipo de ticket", f"#{t.id} {t.nombre}, {pesos(t.precio_venta)}")
        return redirect("tickets:list", event_id=evento.id)
    return render(request, "tickets/form.html", {"form": form, "etapas": etapas, "evento": evento, "title": "Crear tipo"})

@require_role("superadmin", "admin")
def type_edit(request, event_id, pk):
    evento = _evento_del_tenant(request, event_id)
    obj = get_object_or_404(TipoTicket, pk=pk, evento=evento)
    antes = obj.precio_venta
    form = TipoForm(request.POST or None, instance=obj)
    etapas = EtapasFormSet(request.POST or None, instance=obj, prefix="etapas")
    if request.method == "POST" and form.is_valid() and etapas.is_valid():
        form.save()
        etapas.save()
        if etapas.has_changed():
            auditar(request, "Cambió las etapas de precio", f"tipo #{obj.id}")
        if obj.precio_venta != antes:
            auditar(request, "Cambió un precio", f"tipo #{obj.id}: de {pesos(antes)} a {pesos(obj.precio_venta)}")
        elif form.changed_data:
            auditar(request, "Editó un tipo de ticket", f"#{obj.id}: {', '.join(form.changed_data)}")
        return redirect("tickets:list", event_id=evento.id)
    return render(request, "tickets/form.html", {"form": form, "etapas": etapas, "evento": evento, "title": "Editar tipo"})

@require_role("superadmin", "admin")
def type_delete(request, event_id, pk):
    evento = _evento_del_tenant(request, event_id)
    obj = get_object_or_404(TipoTicket, pk=pk, evento=evento)
    if request.method == "POST":
        if request.POST.get("accion") == "desactivar":
            obj.activo = False
            obj.save(update_fields=["activo"])
            auditar(request, "Desactivó un tipo de ticket", f"#{obj.id}")
            messages.success(request, f"«{obj.nombre}» ya no está a la venta.")
            return redirect("tickets:list", event_id=evento.id)
        numero = obj.id
        try:
            obj.delete()
            auditar(request, "Eliminó un tipo de ticket", f"#{numero} {obj.nombre}")
        except ProtectedError:
            messages.error(request, "Este tipo de ticket tiene ventas y no se puede eliminar.")
            return redirect("tickets:delete", event_id=evento.id, pk=obj.pk)
        return redirect("tickets:list", event_id=evento.id)
    return render(request, "tickets/delete_confirm.html", {"obj": obj, "evento": evento})

@require_GET
@require_role("superadmin", "admin")
def tipos_json(request, event_id):
    cuenta = get_current_cuenta(request)
    evento = get_object_or_404(Evento, pk=event_id, cuenta=cuenta)
    data = [{"id": t.id, "nombre": t.nombre} for t in evento.tipos.filter(activo=True)]
    return JsonResponse(data, safe=False)