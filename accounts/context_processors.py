# accounts/context_processors.py
from .utils import cuentas_del_usuario, get_current_cuenta, tiene_rol

def cuenta_activa(request):
    """
    Entrega a los templates la cuenta activa y si el usuario trabaja en alguna.
    """
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {"cuenta_activa": None, "es_equipo": False, "es_admin": False}

    return {
        "cuenta_activa": get_current_cuenta(request),
        "es_equipo": cuentas_del_usuario(user).exists(),
        "es_admin": tiene_rol(request, "superadmin", "admin"),
    }
