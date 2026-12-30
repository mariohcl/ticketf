import datetime
from unittest import mock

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

    def test_solo_los_admin_de_la_cuenta(self):
        d = DiscountCode.objects.create(
            cuenta=self.cuenta, evento=self.evento, nombre="d", codigo="D", monto_descuento=1
        )
        for user in [None, self.sin_rol, self.staff, self.admin_b]:
            with self.subTest(user=user):
                self.client.logout()
                if user:
                    self.client.force_login(user)
                self.assertNotIn(b">D<", self.client.get(reverse("tickets:discounts_list")).content)
                self.client.post(reverse("tickets:discounts_create"), self.datos("HACK"))
                for vista in ["discounts_edit", "discounts_delete"]:
                    self.client.post(reverse(f"tickets:{vista}", args=[d.id]), self.datos("HACK"))
                self.assertEqual(list(DiscountCode.objects.values_list("codigo", flat=True)), ["D"])

        self.client.force_login(self.admin)
        self.client.post(reverse("tickets:discounts_create"), self.datos("BUENO"))
        self.assertTrue(DiscountCode.objects.filter(codigo="BUENO", cuenta=self.cuenta).exists())

    def test_no_acepta_precios_negativos(self):
        self.assertIn("precio", TipoForm({"nombre": "x", "precio": "-1"}).errors)

    def test_el_dia_valido_solo_va_en_tickets_de_un_dia(self):
        datos = {"nombre": "x", "precio": "1", "valid_day": "2027-03-10", "access_policy": "todos_los_dias"}
        self.assertIn("valid_day", TipoForm(datos).errors)

    def test_de_noche_el_descuento_no_cambia_de_dia(self):
        d = DiscountCode(vigente_hasta=datetime.date(2027, 3, 10), monto_descuento=1)
        noche = datetime.datetime(2027, 3, 11, 1, tzinfo=datetime.timezone.utc)  # 22:00 del 10 en Chile
        with mock.patch("django.utils.timezone.now", return_value=noche):
            self.assertTrue(d.disponible())
