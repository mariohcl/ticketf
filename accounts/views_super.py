from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.shortcuts import render, redirect, get_object_or_404
from django import forms
from .models import Cuenta, UsuarioRol, User
from .auditoria import auditar
from .forms import AsignarAdminForm, EditarAdminForm


is_super = user_passes_test(lambda u: u.is_authenticated and u.is_superuser)

class CuentaForm(forms.ModelForm):
    class Meta:
        model = Cuenta
        fields = ["nombre", "rut", "razon_social", "plan", "estado", "comision_porcentaje"]

@login_required
@is_super
def super_cuentas(request):
    cuentas = Cuenta.objects.all().order_by("nombre")
    return render(request, "super/cuentas_list.html", {"cuentas": cuentas})

@login_required
@is_super
def super_crear_cuenta(request):
    form = CuentaForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        cuenta = form.save()
        auditar(request, "Creó la cuenta", cuenta=cuenta)
        return redirect("accounts:super_cuentas")
    return render(request, "super/cuenta_form.html", {"form": form})

@login_required
@is_super
def super_asignar_admin(request, cuenta_id):
    cuenta = get_object_or_404(Cuenta, id=cuenta_id)

    if request.method == "POST":
        form = AsignarAdminForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data["email"]

            # A quien ya tiene cuenta solo se le agrega el rol: su nombre y su clave no se tocan
            user = form.usuario_existente or User.objects.create_user(
                email=email,
                password=form.cleaned_data["password"],
                first_name=form.cleaned_data["nombre"],
            )

            rol, created_rol = UsuarioRol.objects.get_or_create(
                usuario=user,
                cuenta=cuenta,
                defaults={"rol": "admin", "activo": True},
            )

            if not created_rol:
                rol.rol = "admin"
                rol.activo = True
                rol.save()

            auditar(request, "Asignó admin", f"usuario #{user.pk}", cuenta)
            messages.success(
                request,
                f"{email} ahora es ADMIN de la cuenta {cuenta.nombre}."
            )
            return redirect("accounts:ver_admins", cuenta_id=cuenta.id)
    else:
        form = AsignarAdminForm()

    context = {"cuenta": cuenta, "form": form}
    return render(request, "super/asignar_admin.html", context)



@login_required
@is_super
def ver_admins(request, cuenta_id):
    cuenta = get_object_or_404(Cuenta, pk=cuenta_id)

    admins = UsuarioRol.objects.filter(
        cuenta=cuenta,
        rol="admin",
        activo=True
    ).select_related("usuario")

    context = {
        "cuenta": cuenta,
        "admins": admins,
    }

    return render(request, "super/ver_admins.html", context)


@login_required
@is_super
def eliminar_admin(request, cuenta_id, rol_id):
    cuenta = get_object_or_404(Cuenta, pk=cuenta_id)

    rol = get_object_or_404(
        UsuarioRol,
        pk=rol_id,
        cuenta=cuenta,
        rol="admin",
    )

    if request.method == "POST":
        auditar(request, "Quitó admin", f"usuario #{rol.usuario_id}", cuenta)
        rol.delete()
        messages.success(
            request,
            f"Se quitó el admin '{rol.usuario.email}' de la cuenta {cuenta.nombre}."
        )
        return redirect("accounts:ver_admins", cuenta_id=cuenta.id)

    return redirect("accounts:ver_admins", cuenta_id=cuenta.id)


@login_required
@user_passes_test(lambda u: u.is_authenticated and u.is_superuser)
def editar_admin(request, cuenta_id, rol_id):
    # 1. Traer la cuenta
    cuenta = get_object_or_404(Cuenta, id=cuenta_id)

    # 2. Traer el rol (NO al user directo)
    rol = get_object_or_404(
        UsuarioRol,
        id=rol_id,
        cuenta=cuenta,
        rol="admin",
        activo=True,
    )

    # 3. Usuario asociado a ese rol
    user = rol.usuario

    if request.method == "POST":
        form = EditarAdminForm(request.POST, user=user)
        if form.is_valid():
            # actualizar nombre
            user.first_name = form.cleaned_data["nombre"]

            # si viene contraseña nueva, la cambiamos
            nueva_password = form.cleaned_data.get("password")
            if nueva_password:
                user.set_password(nueva_password)

            user.save()
            auditar(request, "Editó admin", f"usuario #{user.pk}" + (", cambió su clave" if nueva_password else ""), cuenta)
            messages.success(request, "Admin actualizado correctamente.")
            return redirect("accounts:ver_admins", cuenta_id=cuenta.id)
    else:
        # inicializamos el formulario con el nombre actual
        form = EditarAdminForm(initial={"nombre": user.first_name})

    context = {
        "cuenta": cuenta,
        "admin": user,
        "form": form,
    }
    return render(request, "super/editar_admin.html", context)


@login_required
@is_super
def super_editar_cuenta(request, cuenta_id):
    # cuenta_id es UUID
    cuenta = get_object_or_404(Cuenta, id=cuenta_id)

    if request.method == "POST":
        form = CuentaForm(request.POST, instance=cuenta)
        if form.is_valid():
            form.save()
            auditar(request, "Editó la cuenta", ", ".join(form.changed_data), cuenta)
            messages.success(request, "Cuenta actualizada correctamente.")
            return redirect("accounts:super_cuentas")
    else:
        form = CuentaForm(instance=cuenta)

    context = {
        "form": form,
        "cuenta": cuenta,
        "modo": "editar",
    }
    return render(request, "super/cuenta_form.html", context)


@login_required
@is_super
def super_eliminar_cuenta(request, cuenta_id):
    cuenta = get_object_or_404(Cuenta, id=cuenta_id)

    if request.method == "POST":
        # Desactivar en vez de eliminar
        nombre = cuenta.nombre
        cuenta.estado = "suspendida"
        cuenta.save()
        auditar(request, "Suspendió la cuenta", cuenta=cuenta)

        messages.success(
            request,
            f"La cuenta '{nombre}' fue desactivada correctamente."
        )
        return redirect("accounts:super_cuentas")

    return render(
        request,
        "super/cuenta_delete_confirm.html",
        {"cuenta": cuenta},
    )


@login_required
@is_super
def super_reactivar_cuenta(request, cuenta_id):
    cuenta = get_object_or_404(Cuenta, id=cuenta_id)

    if request.method == "POST":
        cuenta.estado = "activa"
        cuenta.save()
        auditar(request, "Reactivó la cuenta", cuenta=cuenta)
        messages.success(request, f"La cuenta '{cuenta.nombre}' fue reactivada correctamente.")
        return redirect("accounts:super_cuentas")

    return render(
        request,
        "super/cuenta_reactivate_confirm.html",
        {"cuenta": cuenta},
    )
