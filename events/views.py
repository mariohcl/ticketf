from django.shortcuts import render, redirect, get_object_or_404
from django import forms
from django.contrib import messages
from django.db.models import ProtectedError
from accounts.auditoria import auditar
from accounts.utils import get_current_cuenta, require_role
from .models import Evento

FORMATOS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}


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
            "cupo",
            "cupo_cortesias",
            "max_por_persona",
            "permite_traspaso",
            "codigo_compartido",
        ]
        labels = {
            "fecha_inicio": "Fecha de inicio", "fecha_termino": "Fecha de término",
            "ubicacion": "Lugar", "banner": "Imagen", "descripcion": "Descripción",
        }
        help_texts = {"banner": "JPG, PNG o WebP de hasta 5 MB."}
        widgets = {
            "fecha_inicio": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "fecha_termino": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "descripcion": forms.Textarea(
                attrs={
                    "rows": 4,
                    "class": "form-control",
                }
            ),
        }


    def clean_banner(self):
        banner = self.cleaned_data.get("banner")
        imagen = getattr(banner, "image", None)  # solo si se subió una nueva
        if imagen:
            if imagen.format not in FORMATOS:
                raise forms.ValidationError("Usa una imagen JPG, PNG o WebP.")
            if banner.size > 5 * 1024 * 1024:
                raise forms.ValidationError("La imagen no puede pesar más de 5 MB.")
            if max(imagen.size) > 6000:
                raise forms.ValidationError("La imagen no puede medir más de 6000 píxeles por lado.")
            # La extensión sale del contenido real, no del nombre
            banner.name = f"banner.{FORMATOS[imagen.format]}"
        return banner

    def clean(self):
        cleaned = super().clean()
        inicio, termino = cleaned.get("fecha_inicio"), cleaned.get("fecha_termino")
        if inicio and termino and termino < inicio:
            self.add_error("fecha_termino", "La fecha de término debe ser posterior al inicio.")
        return cleaned


@require_role("superadmin", "admin")
def event_list(request):
    cuenta = get_current_cuenta(request)
    qs = Evento.objects.filter(cuenta=cuenta)
    return render(request, "events/list.html", {"cuenta": cuenta, "eventos": qs})

@require_role("superadmin", "admin")
def event_create(request):
    cuenta = get_current_cuenta(request)
    form = EventoForm(request.POST or None, request.FILES or None)  # 👈
    if request.method == "POST" and form.is_valid():
        e = form.save(commit=False)
        e.cuenta = cuenta
        e.save()
        auditar(request, "Creó un evento", f"#{e.id} {e.nombre}")
        return redirect("events:list")
    return render(request, "events/form.html", {"form": form, "title": "Crear evento"})


@require_role("superadmin", "admin")
def event_edit(request, pk):
    cuenta = get_current_cuenta(request)
    obj = get_object_or_404(Evento, pk=pk, cuenta=cuenta)
    form = EventoForm(request.POST or None, request.FILES or None, instance=obj)  # 👈
    if request.method == "POST" and form.is_valid():
        form.save()
        if form.changed_data:
            auditar(request, "Editó un evento", f"#{obj.id}: {', '.join(form.changed_data)}")
        cambio = {"fecha_inicio", "fecha_termino", "ubicacion"} & set(form.changed_data)
        if (cambio or ("estado" in form.changed_data and obj.estado == "cancelado")) and obj.tickets.filter(
            orden__estado="pagada"
        ).exclude(estado="anulado").exists():
            messages.warning(request, "Este evento ya tiene entradas vendidas. Avisa el cambio a los asistentes.")
            return redirect("orders:evento-avisos", event_id=obj.id)
        return redirect("events:list")
    return render(request, "events/form.html", {"form": form, "title": "Editar evento"})


@require_role("superadmin", "admin")
def event_delete(request, pk):
    cuenta = get_current_cuenta(request)
    obj = get_object_or_404(Evento, pk=pk, cuenta=cuenta)
    if request.method == "POST":
        if request.POST.get("accion") == "desactivar":
            obj.estado = "inactivo"
            obj.save(update_fields=["estado"])
            auditar(request, "Desactivó un evento", f"#{obj.id}")
            messages.success(request, f"«{obj.nombre}» ya no está a la venta.")
            return redirect("events:list")
        numero = obj.id
        try:
            obj.delete()
            auditar(request, "Eliminó un evento", f"#{numero} {obj.nombre}")
        except ProtectedError:
            messages.error(request, "Este evento tiene ventas y no se puede eliminar.")
            return redirect("events:delete", pk=obj.pk)
        return redirect("events:list")
    return render(request, "events/delete_confirm.html", {"obj": obj})
