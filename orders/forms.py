import re

from django import forms


class CorreoForm(forms.Form):
    email = forms.EmailField(error_messages={
        "required": "Falta tu correo.", "invalid": "El correo no es válido.",
    })


class CompradorForm(CorreoForm):
    nombre = forms.CharField(max_length=150, error_messages={"required": "Falta tu nombre."})
    patente = forms.CharField(max_length=10, required=False)

    def __init__(self, *args, pide_patente=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.pide_patente = pide_patente

    def clean_patente(self):
        patente = re.sub(r"[^A-Z0-9]", "", self.cleaned_data["patente"].upper())
        if not self.pide_patente:
            return ""
        if not 4 <= len(patente) <= 8:
            raise forms.ValidationError("Ingresa una patente válida.")
        return patente


class TraspasoForm(CorreoForm):
    nombre = forms.CharField(max_length=150, error_messages={"required": "Falta el nombre."})
