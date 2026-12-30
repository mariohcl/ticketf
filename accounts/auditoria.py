# accounts/auditoria.py
from core.red import ip_cliente
from .models import RegistroAuditoria
from .utils import get_current_cuenta


def auditar(request, accion, detalle="", cuenta=None):
    """Deja constancia de una acción sensible. No incluir claves ni datos personales de compradores."""
    RegistroAuditoria.objects.create(
        usuario=request.user if request.user.is_authenticated else None,
        cuenta=cuenta or get_current_cuenta(request),
        accion=accion,
        detalle=str(detalle)[:300],
        ip=ip_cliente(request),
    )
