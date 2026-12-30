from django.contrib.auth import login
from django.contrib.auth.views import LoginView as DjangoLoginView, LogoutView as DjangoLogoutView
from django.contrib.auth.views import PasswordResetConfirmView as DjangoPasswordResetConfirmView
from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.db.models import Q
from django.http import JsonResponse
from .forms import SignupForm, ProfileForm
from .models import DosPasos, Profile
from core.red import ip_cliente
from .auditoria import auditar
from .limites import agotado, anotar, limitar, olvidar, respuesta_limite
from .utils import get_current_cuenta, require_role
from .verificacion import enviar_verificacion, token_corresponde
from django.contrib.auth import get_user_model
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from orders.models import Ticket
from django.urls import reverse
from django.http import Http404
from django.shortcuts import render, get_object_or_404, redirect
from django.core.exceptions import PermissionDenied


User = get_user_model()


class SimpleLoginForm(forms.Form):
    email = forms.EmailField(label="Email")
    password = forms.CharField(label="Contraseña", widget=forms.PasswordInput)

class LoginView(DjangoLoginView):
    template_name = "accounts/login.html"
    # El AuthenticationForm usa el campo 'username', pero internamente respeta USERNAME_FIELD
    # Mapeamos el input 'email' al name 'username' en el template.
    # Por eso no seteamos authentication_form aquí.

    # Por correo e IP, para que nadie pueda bloquear a otra persona; y por IP sola
    def _claves(self):
        ip = ip_cliente(self.request)
        email = self.request.POST.get("username", "").strip().lower()
        return [("login", f"{email}|{ip}", 5), ("login-ip", ip, 40)]

    def post(self, request, *args, **kwargs):
        if any(agotado(nombre, valor, maximo, 15) for nombre, valor, maximo in self._claves()):
            return respuesta_limite(request)
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        for nombre, valor, _ in self._claves():
            anotar(nombre, valor, 15)
        return super().form_invalid(form)

    def form_valid(self, form):
        nombre, valor, _ = self._claves()[0]
        olvidar(nombre, valor)
        return super().form_valid(form)

class LogoutView(DjangoLogoutView):
    pass

class PasswordResetConfirmView(DjangoPasswordResetConfirmView):
    def form_valid(self, form):
        # Llegó con el enlace que mandamos a su correo: eso demuestra que es suyo
        self.user.email_verificado = True
        return super().form_valid(form)


@limitar("registro", 10, 60)
def register(request):
    """
    Formulario CREAR CUENTA para usuarios normales.
    """
    if request.method == "POST":
        form = SignupForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data["email"].lower()

            # Crear usuario base
            user = User.objects.create_user(
                email=email,
                password=form.cleaned_data["password"],
                first_name=form.cleaned_data["nombres"],
                last_name=form.cleaned_data["apellido1"],
            )

            # Crear perfil con TODOS los datos
            Profile.objects.create(
                user=user,
                nombres=form.cleaned_data["nombres"],
                apellido1=form.cleaned_data["apellido1"],
                apellido2=form.cleaned_data.get("apellido2") or "",
                tipo_doc=form.cleaned_data.get("tipo_doc") or "",
                numero_documento=form.cleaned_data.get("numero_documento") or "",
                telefono_movil=form.cleaned_data["telefono_movil"],
                pais=form.cleaned_data["pais"],
                region=form.cleaned_data.get("region") or "",
                ciudad=form.cleaned_data["ciudad"],
                comuna=form.cleaned_data.get("comuna") or "",
                empresa=form.cleaned_data.get("empresa") or "",
                cargo=form.cleaned_data.get("cargo") or "",
                rubro=form.cleaned_data.get("rubro") or "",
                acepta_terminos=form.cleaned_data["acepta_terminos"],
                recibe_novedades=form.cleaned_data.get("recibe_novedades", False),
            )

            enviar_verificacion(request, user)
            messages.success(
                request, f"Tu cuenta está lista. Te enviamos un correo a {email} para confirmarlo."
            )

            login(request, user)
            return redirect("accounts:profile")
    else:
        form = SignupForm()

    return render(request, "accounts/register.html", {"form": form})


def _tickets_de(user):
    """Sus tickets, solo si confirmó el correo: cualquiera puede registrarse con uno ajeno."""
    if not user.email_verificado:
        return Ticket.objects.none()
    return Ticket.objects.filter(
        Q(orden__comprador_email__iexact=user.email, traspasado=False) | Q(asistente_email__iexact=user.email)
    ).select_related("evento", "tipo", "orden")


@login_required
def verificar_correo(request, token):
    # Exige la sesión de esa misma cuenta y un clic: que un antivirus de correo
    # abra el enlace no basta para confirmar
    valido = token_corresponde(token, request.user)
    if valido and request.method == "POST":
        request.user.email_verificado = True
        request.user.save(update_fields=["email_verificado"])
        messages.success(request, "Tu correo quedó confirmado.")
        return redirect(f"{reverse('accounts:profile')}?tab=tickets")
    return render(request, "accounts/verificar_correo.html", {"valido": valido})


@require_POST
@login_required
@limitar("reenviar", 3, 60, por="usuario")
def reenviar_verificacion(request):
    if request.user.email_verificado or enviar_verificacion(request, request.user):
        messages.success(request, f"Te enviamos un correo a {request.user.email}.")
    else:
        messages.error(request, "No pudimos enviar el correo. Intenta más tarde.")
    return redirect(f"{reverse('accounts:profile')}?tab=tickets")


@login_required
def profile_view(request):
    # Aseguramos que exista el profile
    profile, _ = Profile.objects.get_or_create(
        user=request.user,
        defaults={
            "nombres": request.user.first_name or "",
            "apellido1": request.user.last_name or "",
        },
    )

    tickets = _tickets_de(request.user)

    # Tab activo: 'tickets' o 'datos'
    active_tab = request.GET.get("tab", "datos")

    if request.method == "POST":
        # El POST viene desde el tab "Mis datos"
        form = ProfileForm(request.POST, instance=profile)
        if form.is_valid():
            profile = form.save()

            new_password = form.cleaned_data.get("new_password1")
            if new_password:
                request.user.set_password(new_password)
                request.user.save()
                update_session_auth_hash(request, request.user)
                messages.success(
                    request,
                    "Tu contraseña se ha actualizado correctamente.",
                )
            else:
                messages.success(
                    request,
                    "Tu perfil se ha actualizado correctamente.",
                )

            # Volvemos al tab de datos
            return redirect(f"{reverse('accounts:profile')}?tab=datos")
        else:
            messages.error(request, "Por favor corrige los errores del formulario.")
            active_tab = "datos"
    else:
        form = ProfileForm(instance=profile)

    context = {
        "form": form,
        "user_email": request.user.email,
        "tickets": tickets,
        "active_tab": active_tab,
        "dos_pasos": DosPasos.objects.filter(usuario=request.user, activo=True).exists(),
    }
    return render(request, "accounts/profile.html", context)




@login_required
def profile_api(request):
    """
    API JSON para que el checkout se autorellene.
    """
    profile, _ = Profile.objects.get_or_create(
        user=request.user,
        defaults={
            "nombres": request.user.first_name or "",
            "apellido1": request.user.last_name or "",
        },
    )

    data = {
        "email": request.user.email,
        "nombres": profile.nombres,
        "apellido1": profile.apellido1,
        "apellido2": profile.apellido2,
        "telefono_movil": profile.telefono_movil,
        "pais": profile.pais,
        "region": profile.region,
        "ciudad": profile.ciudad,
    }
    return JsonResponse(data)


@login_required
def profile_tabs(request):
    return render(request, "accounts/profile_tabs.html")


@login_required
def user_tickets(request):
    tickets = _tickets_de(request.user)
    return render(request, "accounts/user_tickets.html", {"tickets": tickets})



@login_required
def user_ticket_detail(request, ticket_id):
    ticket = get_object_or_404(Ticket, id=ticket_id)

    # Seguridad: ticket debe pertenecer al usuario
    if not ticket.es_de(request.user):
        raise Http404("No tienes acceso a este ticket.")

    return render(request, "accounts/user_ticket_detail.html", {"ticket": ticket})



@require_role("superadmin", "admin")
def account_plan(request):
    """El plan se ve aquí. Cambiarlo es cosa del superadmin."""
    cuenta = get_current_cuenta(request)

    if request.method == "POST":
        if not request.user.is_superuser:
            raise PermissionDenied("El plan lo asigna Ticket-F.")

        action = request.POST.get("action")

        if action == "upgrade" and cuenta.plan == "basico":
            return redirect("accounts:account_plan_checkout")

        if action == "downgrade" and cuenta.plan == "premium":
            cuenta.plan = "basico"
            cuenta.save()
            auditar(request, "Cambió el plan", "a Básico")
            messages.success(request, "La cuenta volvió al plan Básico.")
            return redirect("accounts:admin_dashboard")

    context = {
        "cuenta": cuenta,
        "hide_plan_cta": True,   # 👈 ocultar botón del footer aquí
    }
    return render(request, "accounts/account_plan.html", context)



@require_role("superadmin", "admin")
def account_plan_checkout(request):
    if not request.user.is_superuser:
        messages.info(request, "El plan Premium lo activa el equipo de Ticket-F.")
        return redirect("accounts:account_plan")

    cuenta = get_current_cuenta(request)
    if cuenta.plan == "premium":
        return redirect("accounts:account_plan")

    if request.method == "POST":
        cuenta.plan = "premium"
        cuenta.save()
        auditar(request, "Cambió el plan", "a Premium")
        messages.success(request, f"{cuenta.nombre} ahora es Premium.")
        return redirect("accounts:admin_dashboard")

    context = {
        "cuenta": cuenta,
        "hide_plan_cta": True,  
    }
    return render(request, "accounts/account_plan_checkout.html", context)


@require_role("superadmin", "admin")
def premium_heatmap(request):
    cuenta = get_current_cuenta(request)
    if cuenta.plan != "premium":
        raise PermissionDenied("Esta sección es solo para cuentas Premium.")
    return render(request, "accounts/premium_heatmap.html", {"cuenta": cuenta})

@require_role("superadmin", "admin")
def premium_reports(request):
    cuenta = get_current_cuenta(request)
    if cuenta.plan != "premium":
        raise PermissionDenied("Esta sección es solo para cuentas Premium.")
    return render(request, "accounts/premium_reports.html", {"cuenta": cuenta})
