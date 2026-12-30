from django.urls import reverse

from core.pruebas import BaseTestCase
from tickets.models import DiscountCode
from tickets.views import TipoForm


class DescuentosTests(BaseTestCase):
    def datos(self, codigo):
        return {
            "nombre": "x", "codigo": codigo, "evento": self.evento.id,
            "monto_descuento": 15000, "usos_maximos": 999, "activo": "on",
        }

    def test_solo_el_equipo_de_la_cuenta(self):
        d = DiscountCode.objects.create(
            cuenta=self.cuenta, evento=self.evento, nombre="d", codigo="D", monto_descuento=1
        )
        for user in [None, self.sin_rol, self.admin_b]:
            with self.subTest(user=user):
                self.client.logout()
                if user:
                    self.client.force_login(user)
                self.assertNotIn(b">D<", self.client.get(reverse("tickets:discounts_list")).content)
                self.client.post(reverse("tickets:discounts_create"), self.datos("HACK"))
                for vista in ["discounts_edit", "discounts_delete"]:
                    self.client.post(reverse(f"tickets:{vista}", args=[d.id]), self.datos("HACK"))
                self.assertEqual(list(DiscountCode.objects.values_list("codigo", flat=True)), ["D"])

        self.client.force_login(self.staff)
        self.client.post(reverse("tickets:discounts_create"), self.datos("BUENO"))
        self.assertTrue(DiscountCode.objects.filter(codigo="BUENO", cuenta=self.cuenta).exists())

    def test_no_acepta_precios_negativos(self):
        self.assertIn("precio", TipoForm({"nombre": "x", "precio": "-1"}).errors)
