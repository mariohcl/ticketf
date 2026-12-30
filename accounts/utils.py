from django.contrib.auth.views import redirect_to_login
from django.shortcuts import redirect
from functools import wraps
from .models import Cuenta, UsuarioRol

# Roles que trabajan en una cuenta. "customer" es solo comprador
ROLES_EQUIPO = ("superadmin", "admin", "staff")


def cuentas_del_usuario(user):
    """Cuentas donde puede trabajar. El superusuario, en todas; el resto, solo en las activas."""
    if not user.is_authenticated:
        return Cuenta.objects.none()
    if user.is_superuser:
        return Cuenta.objects.order_by("nombre")
    return Cuenta.objects.filter(
        estado="activa",
        id__in=UsuarioRol.objects.filter(
            usuario=user, activo=True, rol__in=ROLES_EQUIPO
        ).values("cuenta"),
    ).order_by("nombre")


def get_current_cuenta(request):
    """
    La cuenta elegida, si el usuario todavía puede trabajar en ella.
    Se revisa en cada petición: así, quitar un rol o suspender una cuenta corta el acceso.
    """
    cuentas = cuentas_del_usuario(request.user)
    cid = request.session.get("cuenta_id")
    if cid:
        return cuentas.filter(id=cid).first()

    # Sin elegir: si trabaja en una sola cuenta, es esa
    if not request.user.is_authenticated or request.user.is_superuser:
        return None
    unica = list(cuentas[:2])
    return unica[0] if len(unica) == 1 else None


def tiene_rol(request, *roles):
    cuenta = get_current_cuenta(request)
    if not cuenta:
        return False
    if request.user.is_superuser:
        return True
    return UsuarioRol.objects.filter(
        usuario=request.user, cuenta=cuenta, rol__in=roles, activo=True
    ).exists()


def require_role(*roles):
    def deco(viewfunc):
        @wraps(viewfunc)
        def _wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if not get_current_cuenta(request):
                return redirect("accounts:select_account")
            if not tiene_rol(request, *roles):
                return redirect("public:home")
            return viewfunc(request, *args, **kwargs)
        return _wrapped
    return deco
