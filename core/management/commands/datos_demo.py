from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounts.models import Cuenta, User, UsuarioRol
from events.models import Evento
from tickets.models import DiscountCode, TipoTicket

CLAVE = "Demo-ticketf-2027"


class Command(BaseCommand):
    help = "Carga una productora, un evento y usuarios ficticios para probar el sitio."

    @transaction.atomic
    def handle(self, *args, **options):
        # La clave es pública: estos usuarios no pueden existir en un sitio real
        if not settings.DEBUG:
            raise CommandError("Este comando solo funciona con DEBUG=True.")

        cuenta, _ = Cuenta.objects.get_or_create(nombre="Productora Demo")
        for rol in ("admin", "staff"):
            email = f"{rol}@demo.cl"
            user = User.objects.filter(email=email).first() or User.objects.create_user(
                email, CLAVE, first_name=rol.title(), email_verificado=True
            )
            UsuarioRol.objects.get_or_create(usuario=user, cuenta=cuenta, defaults={"rol": rol})

        inicio = timezone.localdate()
        evento, _ = Evento.objects.get_or_create(
            cuenta=cuenta,
            slug="feria-demo",
            defaults={
                "nombre": "Feria Demo",
                "estado": "activo",
                "fecha_inicio": inicio,
                "fecha_termino": inicio + timedelta(days=2),
                "ubicacion": "Santiago",
                "descripcion": "Evento ficticio para probar la compra.",
            },
        )
        for nombre, datos in {
            "General": {"precio": 15000},
            "VIP": {"precio": 50000, "is_vip": True},
            "Estacionamiento": {"precio": 5000, "is_parking": True},
            "Pase todos los días": {"precio": 35000, "access_policy": "todos_los_dias", "reentry_rule": "ilimitado"},
            "Estudiante": {"precio": 0, "is_free": True},
        }.items():
            TipoTicket.objects.get_or_create(evento=evento, nombre=nombre, defaults=datos)

        DiscountCode.objects.get_or_create(
            codigo="DEMO10",
            defaults={
                "cuenta": cuenta, "evento": evento, "nombre": "Descuento demo",
                "monto_descuento": 10000, "usos_maximos": 100,
            },
        )

        self.stdout.write(self.style.SUCCESS("Datos de prueba listos."))
        self.stdout.write("Comprar: http://127.0.0.1:8000/orders/public/event/feria-demo/")
        self.stdout.write(f"Panel:   admin@demo.cl o staff@demo.cl, clave {CLAVE}")
        self.stdout.write("Código de descuento: DEMO10")
