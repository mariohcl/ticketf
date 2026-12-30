from django import forms


class CompradorForm(forms.Form):
    email = forms.EmailField()
