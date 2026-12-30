from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.contrib import messages
from .utils import cuentas_del_usuario, get_current_cuenta, require_role

@login_required
def select_account(request):
    cuentas = cuentas_del_usuario(request.user)

    if request.method == "POST":
        elegida = next((c for c in cuentas if str(c.id) == request.POST.get("cuenta_id")), None)
        if elegida:
            request.session["cuenta_id"] = str(elegida.id)
            return redirect("accounts:admin_dashboard")
        messages.error(request, "No tienes acceso a esa cuenta.")

    return render(request, "accounts/select_account.html", {"cuentas": cuentas})


@login_required
@require_role("admin", "staff")
def admin_dashboard(request):
    cuenta = get_current_cuenta(request)
    return render(request, "accounts/admin_dashboard.html", {"cuenta": cuenta})
