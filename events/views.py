from django.shortcuts import render, redirect, get_object_or_404
from django import forms
from django.contrib import messages
from django.db.models import ProtectedError
from accounts.utils import get_current_cuenta, require_role
from .models import Evento

class EventoForm(forms.ModelForm):
    class Meta:
        model = Evento
        fields = [
            "nombre",
            "estado",
            "fecha_inicio",
            "fecha_termino",
            "ubicacion",
            "banner",      
            "descripcion",
            "codigo_compartido",
        ]
        widgets = {
            "descripcion": forms.Textarea(
                attrs={
                    "rows": 4,
                    "class": "form-control",
                }
            ),
        }


    def clean(self):
        cleaned = super().clean()
        inicio, termino = cleaned.get("fecha_inicio"), cleaned.get("fecha_termino")
        if inicio and termino and termino < inicio:
            self.add_error("fecha_termino", "La fecha de término debe ser posterior al inicio.")
        return cleaned


@require_role("admin","staff")
def event_list(request):
    cuenta = get_current_cuenta(request)
    qs = Evento.objects.filter(cuenta=cuenta)
    return render(request, "events/list.html", {"cuenta": cuenta, "eventos": qs})

@require_role("admin","staff")
def event_create(request):
    cuenta = get_current_cuenta(request)
    form = EventoForm(request.POST or None, request.FILES or None)  # 👈
    if request.method == "POST" and form.is_valid():
        e = form.save(commit=False)
        e.cuenta = cuenta
        e.save()
        return redirect("events:list")
    return render(request, "events/form.html", {"form": form, "title": "Crear evento"})


@require_role("admin","staff")
def event_edit(request, pk):
    cuenta = get_current_cuenta(request)
    obj = get_object_or_404(Evento, pk=pk, cuenta=cuenta)
    form = EventoForm(request.POST or None, request.FILES or None, instance=obj)  # 👈
    if request.method == "POST" and form.is_valid():
        form.save()
        return redirect("events:list")
    return render(request, "events/form.html", {"form": form, "title": "Editar evento"})


@require_role("admin","staff")
def event_delete(request, pk):
    cuenta = get_current_cuenta(request)
    obj = get_object_or_404(Evento, pk=pk, cuenta=cuenta)
    if request.method == "POST":
        if request.POST.get("accion") == "desactivar":
            obj.estado = "inactivo"
            obj.save(update_fields=["estado"])
            messages.success(request, f"«{obj.nombre}» ya no está a la venta.")
            return redirect("events:list")
        try:
            obj.delete()
        except ProtectedError:
            messages.error(request, "Este evento tiene ventas y no se puede eliminar.")
            return redirect("events:delete", pk=obj.pk)
        return redirect("events:list")
    return render(request, "events/delete_confirm.html", {"obj": obj})
