from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import LimiteIntentos, RegistroAuditoria
from orders.models import AvisoEnvio, Orden, ValidationLog
from orders.services.datos import anonimizar_ordenes, evento_terminado


class Command(BaseCommand):
    help = (
        "Borra los datos personales que ya no hacen falta, según MESES_CONSERVAR_DATOS. "
        "Conviene programarlo una vez al día. Con --simular solo cuenta."
    )

    def add_arguments(self, parser):
        parser.add_argument("--simular", action="store_true")

    def handle(self, *args, simular=False, **options):
        limite = timezone.now() - timedelta(days=settings.MESES_CONSERVAR_DATOS * 30)
        ordenes = Orden.objects.filter(evento_terminado(limite.date())).exclude(
            comprador_email__endswith="@anonimo.invalid"
        )
        validaciones = ValidationLog.objects.filter(created_at__lt=limite, ip__isnull=False)
        actividad = RegistroAuditoria.objects.filter(creado_en__lt=limite, ip__isnull=False)
        intentos = LimiteIntentos.objects.filter(inicio__lt=timezone.now() - timedelta(days=1))

        self.stdout.write(
            f"Órdenes: {ordenes.count()}. Validaciones: {validaciones.count()}. "
            f"Actividad: {actividad.count()}. Intentos: {intentos.count()}."
        )
        if simular:
            self.stdout.write("Simulación: no se cambió nada.")
            return
        anonimizar_ordenes(ordenes)
        validaciones.update(ip=None, user_agent="")
        actividad.update(ip=None)
        AvisoEnvio.objects.filter(aviso__creado_en__lt=limite).delete()
        intentos.delete()
