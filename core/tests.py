import io
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from transbank.common.integration_type import IntegrationType

from accounts.models import Cuenta
from core.checks import correo_configurado
from core.webpay import wb

VARIABLES = [
    "SECRET_KEY", "DEBUG", "ALLOWED_HOSTS", "CSRF_TRUSTED_ORIGINS", "HTTPS",
    "DETRAS_DE_PROXY", "EMAIL_HOST", "WEBPAY_AMBIENTE", "WEBPAY_COMMERCE_CODE",
    "WEBPAY_API_KEY",
]


class ConfiguracionTests(SimpleTestCase):
    """Cada caso parte en un proceso aparte, porque settings se lee una sola vez."""

    def leer(self, expresion, **variables):
        # Vacías en vez de ausentes: así el .env de quien prueba no influye
        entorno = {**os.environ, **{v: "" for v in VARIABLES}, **variables}
        return subprocess.run(
            [sys.executable, "-c", f"from core import settings as s; print({expresion})"],
            cwd=settings.BASE_DIR, env=entorno, capture_output=True, text=True,
        )

    def test_sin_configurar_no_parte(self):
        r = self.leer("s.DEBUG")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Falta SECRET_KEY", r.stderr)

    def test_clave_de_ejemplo_no_sirve_en_produccion(self):
        r = self.leer("1", SECRET_KEY="CAMBIAR_ESTE_VALOR", DEBUG="False")
        self.assertIn("Falta SECRET_KEY", r.stderr)

    def test_desarrollo_parte_con_el_ejemplo(self):
        r = self.leer(
            "s.DEBUG, s.SECURE_SSL_REDIRECT", SECRET_KEY="CAMBIAR_ESTE_VALOR", DEBUG="True"
        )
        self.assertEqual(r.stdout.strip(), "True False", r.stderr)

    def test_produccion_es_segura_por_defecto(self):
        r = self.leer(
            "s.DEBUG, s.SECURE_SSL_REDIRECT, s.SESSION_COOKIE_SECURE, "
            "s.CSRF_COOKIE_SECURE, s.CSRF_TRUSTED_ORIGINS",
            SECRET_KEY="una-clave-propia", CSRF_TRUSTED_ORIGINS="https://a.cl, https://b.cl",
        )
        self.assertEqual(
            r.stdout.strip(), "False True True True ['https://a.cl', 'https://b.cl']", r.stderr
        )

    def test_correo_usa_smtp_si_hay_servidor(self):
        r = self.leer("s.EMAIL_BACKEND, s.EMAIL_HOST", DEBUG="True", EMAIL_HOST="smtp.a.cl")
        self.assertIn("smtp.EmailBackend smtp.a.cl", r.stdout)

    def test_webpay_en_produccion_exige_credenciales(self):
        r = self.leer("1", DEBUG="True", WEBPAY_AMBIENTE="produccion")
        self.assertIn("WEBPAY_COMMERCE_CODE", r.stderr)

    def test_webpay_rechaza_un_ambiente_desconocido(self):
        r = self.leer("1", DEBUG="True", WEBPAY_AMBIENTE="prod")
        self.assertIn("WEBPAY_AMBIENTE", r.stderr)


class WebpayTests(SimpleTestCase):
    @override_settings(
        WEBPAY_AMBIENTE="integracion", WEBPAY_COMMERCE_CODE="", WEBPAY_API_KEY=""
    )
    def test_integracion_usa_las_credenciales_de_prueba(self):
        opciones = wb().options
        self.assertEqual(opciones.commerce_code, "597055555532")
        self.assertEqual(opciones.integration_type, IntegrationType.TEST)
        self.assertEqual(opciones.timeout, 30)

    @override_settings(
        WEBPAY_AMBIENTE="produccion", WEBPAY_COMMERCE_CODE="123", WEBPAY_API_KEY="abc"
    )
    def test_produccion_usa_las_del_comercio(self):
        opciones = wb().options
        self.assertEqual((opciones.commerce_code, opciones.api_key), ("123", "abc"))
        self.assertEqual(opciones.integration_type, IntegrationType.LIVE)


class AvisoCorreoTests(SimpleTestCase):
    @override_settings(DEBUG=False, EMAIL_HOST="")
    def test_avisa_si_los_correos_no_salen(self):
        self.assertEqual([a.id for a in correo_configurado(None)], ["core.W001"])

    @override_settings(DEBUG=False, EMAIL_HOST="smtp.a.cl")
    def test_no_avisa_si_hay_servidor(self):
        self.assertEqual(correo_configurado(None), [])


class DatosDemoTests(TestCase):
    @override_settings(DEBUG=True)
    def test_se_puede_repetir_y_deja_un_evento_a_la_venta(self):
        for _ in range(2):
            call_command("datos_demo", stdout=io.StringIO())
        r = self.client.get(reverse("orders:public-checkout-step1", args=["feria-demo"]))
        self.assertEqual(len(r.context["tipos"]), 5)

    @override_settings(DEBUG=False)
    def test_no_funciona_en_produccion(self):
        with self.assertRaises(CommandError):
            call_command("datos_demo")


class RespaldoTests(TransactionTestCase):
    def test_respalda_se_puede_leer_y_borra_los_antiguos(self):
        Cuenta.objects.create(nombre="Para respaldar")
        with tempfile.TemporaryDirectory() as carpeta:
            for i in range(3):
                Path(carpeta, f"ticketf-2020010{i}-000000.{'dump' if connection.vendor == 'postgresql' else 'sqlite3'}").touch()
            call_command("respaldar", destino=carpeta, conservar=2, stdout=io.StringIO())
            archivos = sorted(p for p in Path(carpeta).iterdir() if "media" not in p.name)
            self.assertEqual(len(archivos), 2)
            if connection.vendor == "sqlite":
                copia = sqlite3.connect(archivos[-1])
                self.assertEqual(copia.execute("select nombre from accounts_cuenta").fetchall(), [("Para respaldar",)])
                copia.close()
            else:
                self.assertTrue(archivos[-1].read_bytes().startswith(b"PGDMP"))
