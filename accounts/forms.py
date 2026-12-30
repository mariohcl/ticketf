from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from .models import User

from .models import Profile

User = get_user_model()


def _validar_clave(form, campo, clave, user=None):
    """Aplica los validadores de contraseña de Django y muestra el error en el campo."""
    try:
        validate_password(clave, user)
    except forms.ValidationError as e:
        form.add_error(campo, e)


PAIS_CHOICES = [
    ("", "— Selecciona —"),
    ("CL", "Chile"),
    ("AR", "Argentina"),
    ("PE", "Perú"),
    ("BR", "Brasil"),
    ("US", "Estados Unidos"),
    ("OTRO", "Otro"),
]

TIPO_DOC_CHOICES = [
    ("RUT", "RUT"),
    ("Pasaporte", "Pasaporte"),
]


class SignupForm(forms.Form):
    # Nombres / apellidos
    nombres = forms.CharField(label="Nombres", max_length=150)
    apellido1 = forms.CharField(label="Apellido paterno", max_length=150)
    apellido2 = forms.CharField(
        label="Apellido materno", max_length=150, required=False
    )

    # Documento
    tipo_doc = forms.ChoiceField(label="Tipo doc.", choices=TIPO_DOC_CHOICES)
    numero_documento = forms.CharField(label="Número documento", max_length=50)

    # Email
    email = forms.EmailField(label="Email")
    email2 = forms.EmailField(label="Confirmar email")

    # Teléfono
    telefono_movil = forms.CharField(
        label="Teléfono móvil",
        min_length=8,
        help_text="Solo números, al menos 8 dígitos.",
    )

    # Ubicación
    pais = forms.ChoiceField(label="País", choices=PAIS_CHOICES)
    ciudad = forms.CharField(label="Ciudad", max_length=100)
    comuna = forms.CharField(label="Comuna", max_length=100)
    region = forms.CharField(label="Región", max_length=100, required=False)

    # Empresa
    empresa = forms.CharField(label="Empresa / Institución", max_length=200)
    cargo = forms.CharField(label="Cargo", max_length=200)
    rubro = forms.CharField(label="Rubro", max_length=200)

    # Password
    password = forms.CharField(
        label="Contraseña",
        widget=forms.PasswordInput,
    )
    password2 = forms.CharField(
        label="Confirmar contraseña",
        widget=forms.PasswordInput,
    )

    # Checks
    acepta_terminos = forms.BooleanField(
        label=(
            "Acepto los Términos y Condiciones y autorizo el tratamiento "
            "de mis datos personales según la Política de Privacidad."
        )
    )
    recibe_novedades = forms.BooleanField(
        label="Deseo recibir noticias y beneficios de [NOMBRE-SITIO] y sus eventos asociados.",
        required=False,
    )

    # Validaciones
    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError(
                "Ya existe un usuario registrado con este email."
            )
        return email

    def clean(self):
        cleaned = super().clean()

        email = cleaned.get("email")
        email2 = cleaned.get("email2")
        if email and email2 and email.lower() != email2.lower():
            self.add_error("email2", "Los emails no coinciden.")

        pwd = cleaned.get("password")
        pwd2 = cleaned.get("password2")
        if pwd and pwd2 and pwd != pwd2:
            self.add_error("password2", "Las contraseñas no coinciden.")
        elif pwd:
            _validar_clave(self, "password", pwd, User(
                email=email or "",
                first_name=cleaned.get("nombres") or "",
                last_name=cleaned.get("apellido1") or "",
            ))

        return cleaned


class ProfileForm(forms.ModelForm):
    # Campos extra SOLO para cambiar la contraseña (opcionales)
    current_password = forms.CharField(
        label="Contraseña actual (solo si la vas a cambiar)",
        widget=forms.PasswordInput,
        required=False,
    )
    new_password1 = forms.CharField(
        label="Nueva contraseña",
        widget=forms.PasswordInput,
        required=False,
    )
    new_password2 = forms.CharField(
        label="Confirmar nueva contraseña",
        widget=forms.PasswordInput,
        required=False,
    )

    class Meta:
        model = Profile
        fields = [
            "nombres",
            "apellido1",
            "apellido2",
            "telefono_movil",
            "pais",
            "region",
            "ciudad",
            "comuna",
            "empresa",
            "cargo",
            "rubro",
            "recibe_novedades",
        ]

    def clean(self):
        cleaned = super().clean()
        p1 = cleaned.get("new_password1")
        p2 = cleaned.get("new_password2")

        # Si el usuario quiere cambiar contraseña, deben coincidir
        if p1 or p2:
            if not self.instance.user.check_password(cleaned.get("current_password") or ""):
                self.add_error("current_password", "La contraseña actual no es correcta.")
            elif p1 != p2:
                self.add_error("new_password2", "Las contraseñas no coinciden.")
            else:
                _validar_clave(self, "new_password1", p1, self.instance.user)
        return cleaned
    

class AsignarAdminForm(forms.Form):
    nombre = forms.CharField(
        label="Nombre",
        max_length=150,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    email = forms.EmailField(
        label="Email",
        widget=forms.EmailInput(attrs={"class": "form-control"}),
    )
    password = forms.CharField(
        label="Contraseña",
        required=False,  # solo hace falta si el usuario es nuevo
        widget=forms.PasswordInput(attrs={"class": "form-control"}),
    )
    confirm_password = forms.CharField(
        label="Confirmar contraseña",
        required=False,
        widget=forms.PasswordInput(attrs={"class": "form-control"}),
    )

    def clean(self):
        cleaned = super().clean()
        email = (cleaned.get("email") or "").lower()
        cleaned["email"] = email
        self.usuario_existente = User.objects.filter(email__iexact=email).first() if email else None
        if self.usuario_existente or not email:
            return cleaned

        pwd = cleaned.get("password")
        if not pwd:
            self.add_error("password", "Es un usuario nuevo: define una contraseña.")
        elif pwd != cleaned.get("confirm_password"):
            self.add_error("confirm_password", "Las contraseñas no coinciden.")
        else:
            _validar_clave(self, "password", pwd, User(email=email, first_name=cleaned.get("nombre") or ""))
        return cleaned


class EditarAdminForm(forms.Form):
    nombre = forms.CharField(
        label="Nombre",
        max_length=150,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    password = forms.CharField(
        label="Nueva contraseña",
        required=False,  # vacío = no cambiar
        widget=forms.PasswordInput(attrs={"class": "form-control"}),
        help_text="Déjala en blanco si no quieres cambiarla.",
    )

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("password"):
            _validar_clave(self, "password", cleaned["password"], self.user)
        return cleaned
