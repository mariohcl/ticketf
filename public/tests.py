import re

from django.conf import settings
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from core.dinero import pesos
from core.pruebas import BaseTestCase
from orders.services.checkout import crear_orden_pendiente, finalizar_pago_y_generar_codigo


class TextosTests(SimpleTestCase):
    def test_pesos(self):
        self.assertEqual([pesos(n) for n in (0, 900, 15000, 1234567, -500, None)],
                         ["$0", "$900", "$15.000", "$1.234.567", "−$500", "$0"])

    def test_no_quedan_textos_de_relleno(self):
        for p in (settings.BASE_DIR / "templates").rglob("*.*"):
            with self.subTest(plantilla=p.name):
                self.assertNotRegex(
                    p.read_text(encoding="utf-8"),
                    r"(?i)lorem ipsum|NOMBRE-SITIO|contentReference|via\.placeholder|Security Certification|\$XX",
                )


class PantallasTests(BaseTestCase):
    def setUp(self):
        hoy = timezone.localdate()
        self.evento.fecha_inicio = self.evento.fecha_termino = hoy
        self.evento.save()
        orden = crear_orden_pendiente(
            evento=self.evento, comprador_email="a@x.cl",
            items=[{"tipo_ticket_id": self.general.id, "cantidad": 3}],
        )
        finalizar_pago_y_generar_codigo(orden, medio_pago="webpay")
        orden.tickets.filter(pk=orden.tickets.first().pk).update(estado="quemado", used_at=timezone.now())
        self.orden = orden

    def test_publicas(self):
        for vista in ("public:home", "orders:public-home", "public:privacy_policy", "public:cookie_policy",
                      "public:terms_of_use", "public:data_protection_law", "accounts:register_normal"):
            with self.subTest(vista=vista):
                self.assertEqual(self.client.get(reverse(vista)).status_code, 200)

    def test_el_contacto_solo_aparece_si_existe(self):
        paginas = [reverse(v) for v in ("public:home", "public:privacy_policy", "public:terms_of_use", "public:data_protection_law")]
        for url in paginas:
            with self.settings(CORREO_CONTACTO=""):
                self.assertNotContains(self.client.get(url), "mailto:")
            with self.settings(CORREO_CONTACTO="hola@ejemplo.cl"):
                self.assertContains(self.client.get(url), "mailto:hola@ejemplo.cl")

    def test_los_formularios_conservan_sus_fechas(self):
        """En español, Django escribiría 30/12/2026 y el navegador mostraría el campo vacío."""
        self.client.force_login(self.admin)
        html = self.client.get(reverse("events:edit", args=[self.evento.id])).content.decode()
        self.assertEqual(html.count(f'value="{self.evento.fecha_inicio.isoformat()}"'), 2)

    def test_los_porcentajes_no_rompen_los_estilos(self):
        self.client.force_login(self.admin)
        html = self.client.get(reverse("orders:event-analytics", args=[self.evento.id])).content.decode()
        self.assertIn("width: 33.33%", html)
        self.assertNotRegex(html, r'style="[^"]*\d,\d')

    def test_textos_legibles_en_el_panel(self):
        self.client.force_login(self.admin)
        lista = self.client.get(reverse("tickets:list", args=[self.evento.id]))
        self.assertContains(lista, "$15.000")
        for vista, args in [("tickets:list", [self.evento.id]), ("orders:detail", [self.orden.id]), ("events:list", [])]:
            texto = re.sub(r"<[^>]+>", " ", self.client.get(reverse(vista, args=args)).content.decode())
            self.assertNotRegex(texto, r"todos_los_dias|una_vez_por_dia|un_dia|\bTrue\b|quemado")

    def test_reporte_premium_con_datos_reales(self):
        self.client.force_login(self.admin)
        url = reverse("accounts:premium_reports")
        self.assertEqual(self.client.get(url).status_code, 403)
        self.cuenta.plan = "premium"
        self.cuenta.save()
        c = self.client.get(url).context
        self.assertEqual((c["total"]["entradas"], c["total"]["neto"], c["curva"]["montos"][-1]), (3, 45000, 45000))
        self.assertRedirects(self.client.get(reverse("accounts:premium_heatmap")), url)
