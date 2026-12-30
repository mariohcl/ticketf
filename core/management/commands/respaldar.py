import os
import sqlite3
import subprocess
import tarfile
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.utils import timezone


class Command(BaseCommand):
    help = "Respalda la base de datos y las imágenes subidas. Conviene programarlo cada noche."

    def add_arguments(self, parser):
        parser.add_argument("--destino", default=str(settings.BASE_DIR / "respaldos"))
        parser.add_argument("--conservar", type=int, default=14, help="Cuántos respaldos dejar")

    def handle(self, *args, destino, conservar, **options):
        if conservar < 1:
            raise CommandError("--conservar debe ser 1 o más.")
        carpeta = Path(destino)
        carpeta.mkdir(parents=True, exist_ok=True, mode=0o700)
        nombre = f"ticketf-{timezone.localtime():%Y%m%d-%H%M%S}"

        if connection.vendor == "postgresql":
            base = carpeta / f"{nombre}.dump"
            self._postgres(base)
        else:
            base = carpeta / f"{nombre}.sqlite3"
            self._sqlite(base)
        base.chmod(0o600)

        # Las imágenes van en un archivo aparte
        if Path(settings.MEDIA_ROOT).is_dir():
            media = carpeta / f"{nombre}-media.tar.gz"
            with tarfile.open(media, "w:gz") as tar:
                tar.add(settings.MEDIA_ROOT, arcname="media")
            media.chmod(0o600)

        for patron in ("ticketf-*.dump", "ticketf-*.sqlite3", "ticketf-*-media.tar.gz"):
            for viejo in sorted(carpeta.glob(patron))[:-conservar]:
                viejo.unlink()
        self.stdout.write(self.style.SUCCESS(f"Respaldo listo: {base}"))

    def _postgres(self, archivo):
        db = connection.settings_dict
        # La clave va por variable de entorno: en los argumentos la vería cualquiera en el servidor
        entorno = {**os.environ, "PGPASSWORD": db["PASSWORD"] or ""}
        try:
            subprocess.run(
                ["pg_dump", "-Fc", "--no-owner", "-h", db["HOST"], "-p", str(db["PORT"]),
                 "-U", db["USER"], "-f", str(archivo), db["NAME"]],
                env=entorno, check=True, capture_output=True, text=True,
            )
        except FileNotFoundError:
            raise CommandError("Falta pg_dump. Instala el cliente de PostgreSQL.")
        except subprocess.CalledProcessError as e:
            archivo.unlink(missing_ok=True)
            raise CommandError(f"pg_dump falló: {e.stderr.strip()}")

    def _sqlite(self, archivo):
        connection.ensure_connection()
        copia = sqlite3.connect(archivo)
        try:
            connection.connection.backup(copia)
        finally:
            copia.close()
