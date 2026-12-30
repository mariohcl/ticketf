# tickets/views_discounts.py
from django.shortcuts import render, redirect, get_object_or_404
from django import forms
from core.dinero import pesos
from accounts.auditoria import auditar
from accounts.utils import get_current_cuenta, require_role
from events.models import Evento
from tickets.models import TipoTicket, DiscountCode
from django.contrib import messages

class DiscountForm(forms.ModelForm):
    class Meta:
        model = DiscountCode
        fields = [
            "nombre", "codigo", "evento", "tipo_ticket",
            "monto_descuento", "usos_maximos",
            "vigente_desde", "vigente_hasta", "activo",
        ]
        widgets = {
            "vigente_desde": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "vigente_hasta": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Inputs de texto / número
        for name in ["nombre", "codigo", "monto_descuento", "usos_maximos"]:
            self.fields[name].widget.attrs.update({"class": "form-control"})
        # Selects
        for name in ["evento", "tipo_ticket"]:
            self.fields[name].widget.attrs.update({"class": "form-select"})
        # Checkbox
        self.fields["activo"].widget.attrs.update({"class": "form-check-input"})


    def clean(self):
        cleaned = super().clean()
        tipo, evento = cleaned.get("tipo_ticket"), cleaned.get("evento")
        if tipo and evento and tipo.evento_id != evento.id:
            self.add_error("tipo_ticket", "Ese ticket es de otro evento.")
        return cleaned


@require_role("superadmin", "admin")
def discounts_list(request):
    cuenta = get_current_cuenta(request)
    qs = DiscountCode.objects.filter(cuenta=cuenta).select_related("evento", "tipo_ticket")
    return render(request, "tickets/discounts_list.html", {"cuenta": cuenta, "items": qs})

@require_role("superadmin", "admin")
def discounts_create(request):
    cuenta = get_current_cuenta(request)

    form = DiscountForm(request.POST or None)
    form.fields["evento"].queryset = Evento.objects.filter(cuenta=cuenta)
    form.fields["tipo_ticket"].queryset = TipoTicket.objects.filter(evento__cuenta=cuenta)

    if request.method == "POST" and form.is_valid():
        d = form.save(commit=False)
        d.cuenta = cuenta
        vd, vh = d.vigente_desde, d.vigente_hasta
        if vd and vh and vd > vh:
            form.add_error("vigente_hasta", "La fecha de término debe ser posterior al inicio.")
        else:
            d.usos_actuales = 0
            d.save()
            auditar(request, "Creó un descuento", f"{d.codigo}: {pesos(d.monto_descuento)}, {d.usos_maximos} usos")
            return redirect("tickets:discounts_list")

    return render(request, "tickets/discounts_form.html", {"cuenta": cuenta, "form": form})

@require_role("superadmin", "admin")
def discounts_edit(request, pk):
    cuenta = get_current_cuenta(request)
    descuento = get_object_or_404(DiscountCode, pk=pk, cuenta=cuenta)

    form = DiscountForm(request.POST or None, instance=descuento)
    # limitar selects a la cuenta actual
    form.fields["evento"].queryset = Evento.objects.filter(cuenta=cuenta)
    form.fields["tipo_ticket"].queryset = TipoTicket.objects.filter(evento__cuenta=cuenta)

    if request.method == "POST" and form.is_valid():
        d = form.save(commit=False)
        vd, vh = d.vigente_desde, d.vigente_hasta
        if vd and vh and vd > vh:
            form.add_error("vigente_hasta", "La fecha de término debe ser posterior al inicio.")
        else:
            # NO tocamos usos_actuales aquí, solo se modifica lo que venga del form
            d.save()
            auditar(request, "Editó un descuento", f"{d.codigo}: {', '.join(form.changed_data)}")
            messages.success(request, "Descuento actualizado correctamente.")
            return redirect("tickets:discounts_list")

    return render(
        request,
        "tickets/discounts_form.html",
        {"cuenta": cuenta, "form": form},
    )

@require_role("superadmin", "admin")
def discounts_delete(request, pk):
    cuenta = get_current_cuenta(request)
    descuento = get_object_or_404(DiscountCode, pk=pk, cuenta=cuenta)

    if request.method == "POST":
        nombre = descuento.codigo
        descuento.delete()
        auditar(request, "Eliminó un descuento", nombre)
        messages.success(request, f"El descuento '{nombre}' fue eliminado correctamente.")
        return redirect("tickets:discounts_list")

    return render(
        request,
        "tickets/discounts_delete_confirm.html",
        {"cuenta": cuenta, "obj": descuento},
    )
