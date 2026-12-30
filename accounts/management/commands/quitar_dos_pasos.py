from django.core.management.base import BaseCommand, CommandError

from accounts.models import DosPasos, RegistroAuditoria


class Command(BaseCommand):
    help = "Quita la verificación en dos pasos a quien perdió el celular y los códigos de respaldo."

    def add_arguments(self, parser):
        parser.add_argument("email")

    def handle(self, *args, email, **options):
        dispositivo = DosPasos.objects.filter(usuario__email__iexact=email).first()
        if not dispositivo:
            raise CommandError("Ese usuario no tiene verificación en dos pasos.")
        RegistroAuditoria.objects.create(
            usuario=dispositivo.usuario, accion="Se quitó su verificación en dos pasos", detalle="Desde el servidor"
        )
        dispositivo.delete()
        self.stdout.write(self.style.SUCCESS(f"Listo. {email} tendrá que activarla de nuevo."))
