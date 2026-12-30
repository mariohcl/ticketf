# accounts/views_seguridad.py
import base64
import io

import qrcode
from django import forms
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import url_has_allowed_host_and_scheme, urlsafe_base64_encode
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from orders.models import Orden
from orders.services.datos import anonimizar_ordenes, evento_terminado
from . import dos_pasos as dp
from .auditoria import auditar
from .limites import agotado, anotar, olvidar, respuesta_limite
from .models import DosPasos, RegistroAuditoria, User, UsuarioRol
from .utils import cuentas_del_usuario, get_current_cuenta, require_role

INTENTOS, MINUTOS = 5, 15


def _siguiente(request):
    url = request.POST.get("next") or request.GET.get("next") or ""
    if url_has_allowed_host_and_scheme(url, {request.get_host()}, request.is_secure()):
        return url
    return reverse("public:home")


# ---------- Verificación en dos pasos ----------
@never_cache
@login_required
def dos_pasos(request):
    """Pide el código después de la clave."""
    dispositivo = DosPasos.objects.filter(usuario=request.user, activo=True).first()
    if not dispositivo:
        return redirect(_siguiente(request))

    if request.method == "POST":
        if agotado("dos-pasos", request.user.pk, INTENTOS, MINUTOS):
            return respuesta_limite(request)
        codigo = request.POST.get("codigo", "")
        respaldo = False
        correcto = dp.codigo_correcto(dispositivo, codigo)
        if not correcto:
            correcto = respaldo = dp.usar_respaldo(dispositivo, codigo)
        if correcto:
            olvidar("dos-pasos", request.user.pk)
            request.session.cycle_key()
            request.session["dos_pasos"] = request.user.pk
            if respaldo:
                auditar(request, "Entró con un código de respaldo")
                dispositivo.refresh_from_db()
                messages.warning(request, f"Te quedan {len(dispositivo.respaldos)} códigos de respaldo.")
            return redirect(_siguiente(request))
        anotar("dos-pasos", request.user.pk, MINUTOS)
        messages.error(request, "El código no es correcto o ya se usó.")

    return render(request, "accounts/dos_pasos.html", {"next": _siguiente(request)})


@never_cache
@login_required
def dos_pasos_activar(request):
    dispositivo, _ = DosPasos.objects.get_or_create(
        usuario=request.user, defaults={"secreto": dp.nuevo_secreto()}
    )
    if dispositivo.activo:
        return redirect(f"{reverse('accounts:profile')}?tab=datos")

    if request.method == "POST":
        if agotado("dos-pasos", request.user.pk, INTENTOS, MINUTOS):
            return respuesta_limite(request)
        if dp.codigo_correcto(dispositivo, request.POST.get("codigo")):
            dispositivo.activo = True
            dispositivo.save(update_fields=["activo"])
            codigos = dp.crear_respaldos(dispositivo)
            request.session["dos_pasos"] = request.user.pk
            auditar(request, "Activó la verificación en dos pasos")
            return render(
                request, "accounts/dos_pasos_respaldos.html", {"codigos": codigos, "next": _siguiente(request)}
            )
        anotar("dos-pasos", request.user.pk, MINUTOS)
        messages.error(request, "El código no es correcto. Revisa que la hora del celular sea automática.")

    buf = io.BytesIO()
    qrcode.make(dp.enlace_app(request.user, dispositivo.secreto)).save(buf, format="PNG")
    return render(request, "accounts/dos_pasos_activar.html", {
        "qr": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode(),
        "secreto": dispositivo.secreto,
        "next": _siguiente(request),
        "obligatorio": dp.debe_usarlos(request.user),
    })


@require_POST
@login_required
def dos_pasos_desactivar(request):
    if dp.debe_usarlos(request.user):
        messages.error(request, "Tu rol exige la verificación en dos pasos.")
    elif agotado("clave", request.user.pk, INTENTOS, MINUTOS):
        return respuesta_limite(request)
    elif not request.user.check_password(request.POST.get("password", "")):
        anotar("clave", request.user.pk, MINUTOS)
        messages.error(request, "La contraseña no es correcta.")
    else:
        DosPasos.objects.filter(usuario=request.user).delete()
        auditar(request, "Desactivó la verificación en dos pasos")
        messages.success(request, "Desactivaste la verificación en dos pasos.")
    return redirect(f"{reverse('accounts:profile')}?tab=datos")


# ---------- Equipo de la cuenta ----------
class StaffForm(forms.Form):
    email = forms.EmailField(label="Correo")
    nombre = forms.CharField(label="Nombre", max_length=150)


def _invitar(request, user, cuenta):
    """Quien es nuevo crea su propia clave con el enlace: nadie más la conoce."""
    enlace = request.build_absolute_uri(reverse("accounts:password_reset_confirm", kwargs={
        "uidb64": urlsafe_base64_encode(force_bytes(user.pk)),
        "token": default_token_generator.make_token(user),
    }))
    send_mail(
        f"Te agregaron al equipo de {' '.join(cuenta.nombre.split())}",
        render_to_string("accounts/email_invitacion.txt", {"cuenta": cuenta, "enlace": enlace, "user": user}),
        None, [user.email], fail_silently=True,
    )


@require_role("superadmin", "admin")
def equipo(request):
    """El admin agrega y quita al personal de la puerta. A otros admins los maneja el superadmin."""
    cuenta = get_current_cuenta(request)
    form = StaffForm(request.POST or None)

    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"].lower()
        user = User.objects.filter(email__iexact=email).first()
        nuevo = user is None
        if nuevo:
            user = User.objects.create_user(email, None, first_name=form.cleaned_data["nombre"])
        rol, creado = UsuarioRol.objects.get_or_create(usuario=user, cuenta=cuenta, defaults={"rol": "staff"})
        if not creado and rol.activo and rol.rol in ("admin", "superadmin"):
            messages.error(request, "Esa persona ya es administradora de la cuenta.")
        else:
            UsuarioRol.objects.filter(pk=rol.pk).update(rol="staff", activo=True)
            if nuevo:
                _invitar(request, user, cuenta)
            auditar(request, "Agregó staff", f"usuario #{user.pk}")
            messages.success(
                request,
                f"{email} ya puede validar. "
                + ("Le enviamos un correo para crear su clave." if nuevo else "Entra con su clave de siempre."),
            )
        return redirect("accounts:equipo")

    miembros = UsuarioRol.objects.filter(cuenta=cuenta, activo=True).exclude(rol="customer").select_related("usuario")
    return render(request, "accounts/equipo.html", {"cuenta": cuenta, "form": form, "miembros": miembros})


@require_POST
@require_role("superadmin", "admin")
def equipo_quitar(request, rol_id):
    rol = get_object_or_404(UsuarioRol, pk=rol_id, cuenta=get_current_cuenta(request), rol="staff")
    auditar(request, "Quitó staff", f"usuario #{rol.usuario_id}")
    rol.delete()
    messages.success(request, "Ya no puede validar en esta cuenta.")
    return redirect("accounts:equipo")


@require_role("superadmin", "admin")
def auditoria(request):
    registros = RegistroAuditoria.objects.select_related("usuario", "cuenta")
    todas = request.user.is_superuser and request.GET.get("todas") == "1"
    if not todas:
        registros = registros.filter(cuenta=get_current_cuenta(request))
    pagina = Paginator(registros, 50).get_page(request.GET.get("page"))
    return render(request, "accounts/auditoria.html", {
        "cuenta": get_current_cuenta(request), "page_obj": pagina, "todas": todas,
    })


# ---------- Datos personales ----------
def _ordenes_de(user):
    if not user.email_verificado:
        return Orden.objects.none()
    return Orden.objects.filter(comprador_email__iexact=user.email)


@login_required
def mis_datos(request):
    """Copia de los datos personales, en un formato que se puede llevar a otro servicio."""
    user, perfil = request.user, getattr(request.user, "profile", None)
    datos = {
        "cuenta": {"email": user.email, "creada_en": user.date_joined, "ultimo_ingreso": user.last_login},
        "perfil": {
            c.name: getattr(perfil, c.name) for c in perfil._meta.fields if c.name not in ("id", "user")
        } if perfil else None,
        "compras": [
            {
                "orden": o.id, "evento": o.evento.nombre, "estado": o.estado, "total": o.total, "fecha": o.created_at,
                "tickets": [{"tipo": t.tipo.nombre, "estado": t.estado} for t in o.tickets.all()],
            }
            for o in _ordenes_de(user).select_related("evento").prefetch_related("tickets__tipo")
        ],
    }
    resp = JsonResponse(datos, json_dumps_params={"indent": 2, "ensure_ascii": False})
    resp["Content-Disposition"] = 'attachment; filename="mis-datos-ticketf.json"'
    return resp


@login_required
def eliminar_mi_cuenta(request):
    user = request.user
    es_equipo = user.is_superuser or cuentas_del_usuario(user).exists()

    if request.method == "POST" and not es_equipo:
        if agotado("clave", user.pk, INTENTOS, MINUTOS):
            return respuesta_limite(request)
        if user.check_password(request.POST.get("password", "")):
            anonimizar_ordenes(_ordenes_de(user).filter(evento_terminado()))
            logout(request)
            user.delete()
            messages.success(request, "Eliminamos tu cuenta y tus datos.")
            return redirect("public:home")
        anotar("clave", user.pk, MINUTOS)
        messages.error(request, "La contraseña no es correcta.")

    pendientes = _ordenes_de(user).filter(estado="pagada").exclude(evento_terminado()).exists()
    return render(request, "accounts/eliminar_cuenta.html", {"es_equipo": es_equipo, "pendientes": pendientes})
