"""Cupos, etapas, traspasos, puerta, devoluciones, avisos y liquidación."""
import io
from datetime import date, timedelta
from unittest import mock

from django.core import mail
from django.core.management import call_command
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from transbank.error.transbank_error import TransbankError

from orders.models import AccessPoint, AccessRole, AvisoEnvio, Devolucion, Orden, Ticket, ValidationLog
from orders.services.checkout import CompraError, SinCupo, crear_orden_pendiente, finalizar_pago_y_generar_codigo
from orders.services.cupos import tipos_para_vender
from orders.services.ventas import liquidacion
from orders.tests import ComprasTestCase
from tickets.models import DiscountCode, TipoTicket


class CuposTests(ComprasTestCase):
    def vencer(self, orden):
        Orden.objects.filter(pk=orden.pk).update(reserva_hasta=timezone.now() - timedelta(minutes=6))

    def test_la_reserva_aparta_y_al_vencer_vuelve_a_la_venta(self):
        self.general.cupo = 2
        self.general.save()
        orden = self.reservar((self.general, 2))
        self.assertIsNone(self.reservar((self.general, 1), cliente=Client()))
        self.assertContains(self.client.get(reverse("orders:public-checkout-step1", args=["feria"])), "Agotado")
        self.vencer(orden)
        self.assertTrue(self.reservar((self.general, 1), cliente=Client()))
        # Quien dejó pasar el tiempo no puede pagar
        self.enviar_datos(orden)
        self.webpay.create.assert_not_called()

    def test_cancelar_libera(self):
        self.general.cupo = 1
        self.general.save()
        orden = self.reservar((self.general, 1))
        self.client.post(reverse("orders:public-checkout-cancelar", args=[orden.codigo]))
        self.assertTrue(self.reservar((self.general, 1), cliente=Client()))

    def test_cupo_del_evento_entre_tipos_sin_contar_autos(self):
        auto = TipoTicket.objects.create(evento=self.evento, nombre="Auto", precio=1, is_parking=True)
        self.evento.cupo = 3
        self.evento.save()
        self.assertIsNone(self.reservar((self.general, 2), (self.vip, 2)))
        self.assertTrue(self.reservar((self.general, 2), (self.vip, 1), (auto, 1)))
        self.assertIsNone(self.reservar((self.gratis, 1), cliente=Client()))

    def test_el_panel_tampoco_pasa_el_cupo_y_anular_lo_libera(self):
        self.general.cupo = 1
        self.general.save()
        orden = self.orden_pagada((self.general, 1))
        crear = lambda: crear_orden_pendiente(evento=self.evento, items=self.items((self.general, 1)), desde_panel=True)
        self.assertRaises(CompraError, crear)
        orden.tickets.update(estado="anulado")
        self.assertTrue(crear())

    def test_un_rechazo_no_suelta_la_reserva(self):
        self.pagar((self.general, 1))
        orden = Orden.objects.get()
        self.aprobar(orden, response_code=-1, status="FAILED")
        r = self.volver(token_ws=orden.webpay_token)
        self.assertContains(r, reverse("orders:public-checkout-step3", args=[orden.codigo]))
        self.enviar_datos(orden)
        nuevo = Orden.objects.get()
        self.assertNotEqual(nuevo.webpay_token, orden.webpay_token)
        self.aprobar(nuevo)
        self.volver(token_ws=nuevo.webpay_token)
        self.assertEqual(nuevo.tickets.count(), 1)

    def test_pago_tardio_con_y_sin_cupo(self):
        self.general.cupo = 1
        self.general.save()
        self.pagar((self.general, 1))
        orden = Orden.objects.get()
        self.vencer(orden)
        rival = self.reservar((self.general, 1), cliente=Client())
        self.assertRaises(SinCupo, finalizar_pago_y_generar_codigo, orden, medio_pago="webpay")

        self.aprobar(orden)
        with mock.patch("orders.services.devoluciones.wb") as wb:
            wb().refund.return_value = {"type": "REVERSED"}
            r = self.volver(token_ws=orden.webpay_token)
            self.volver(token_ws=orden.webpay_token)
        wb().refund.assert_called_once_with(orden.webpay_token, 15000)
        self.assertContains(r, "Se agotaron")
        orden.refresh_from_db()
        self.assertEqual((orden.estado, orden.tickets.count(), orden.devoluciones.get().estado), ("devuelta", 0, "hecha"))

        # Si la otra persona suelta la suya, el que paga tarde sí alcanza
        self.vencer(rival)
        self.assertTrue(finalizar_pago_y_generar_codigo(rival, medio_pago="webpay"))


class EtapasTests(ComprasTestCase):
    def estado(self, tipo):
        return next(t for t in tipos_para_vender(self.evento) if t == tipo)

    def test_fechas_de_venta(self):
        ahora = timezone.now()
        for desde, hasta, esperado in [
            (ahora + timedelta(days=1), None, "proximamente"), (None, ahora - timedelta(days=1), "cerrada"),
            (ahora - timedelta(days=1), ahora + timedelta(days=1), "disponible"),
        ]:
            self.general.venta_desde, self.general.venta_hasta = desde, hasta
            self.general.save()
            self.assertEqual(self.estado(self.general).estado_venta, esperado)
            self.assertEqual(bool(self.reservar((self.general, 1))), esperado == "disponible")

    def test_la_preventa_termina_por_cupo_y_se_reparte(self):
        self.general.etapas.create(nombre="Preventa", precio=10000, cupo=3)
        self.assertEqual(self.estado(self.general).precio_actual, 10000)
        self.orden_pagada((self.general, 2))
        orden = self.reservar((self.general, 3))
        self.assertEqual(
            list(orden.items.order_by("precio_unitario").values_list("cantidad", "precio_unitario")), [(1, 10000), (2, 15000)]
        )
        self.assertEqual(orden.total, 40000)
        self.assertEqual(self.estado(self.general).precio_actual, 15000)

    def test_la_preventa_termina_por_fecha(self):
        ahora = timezone.now()
        self.general.etapas.create(nombre="Preventa", precio=10000, hasta=ahora - timedelta(minutes=1), posicion=1)
        self.general.etapas.create(nombre="Última hora", precio=20000, posicion=2)
        self.assertEqual(self.reservar((self.general, 1)).total, 20000)

    def test_minimo_y_maximo(self):
        self.general.min_por_orden, self.general.maximo_por_orden = 2, 3
        self.general.save()
        self.assertEqual([bool(self.reservar((self.general, n))) for n in (1, 2, 3, 4)], [False, True, True, False])

    def test_se_configuran_en_el_formulario(self):
        self.client.force_login(self.admin)
        url = reverse("tickets:edit", args=[self.evento.id, self.general.id])
        datos = {
            "nombre": "General", "precio": "15000", "access_policy": "un_dia", "reentry_rule": "ilimitado", "activo": "on",
            "min_por_orden": 1, "maximo_por_orden": 10, "venta_desde": "2027-01-10T09:30",
            "etapas-TOTAL_FORMS": 1, "etapas-INITIAL_FORMS": 0, "etapas-0-nombre": "Preventa",
            "etapas-0-precio": 9000, "etapas-0-posicion": 1, "etapas-0-hasta": "2027-01-20T23:59",
        }
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        self.general.refresh_from_db()
        self.assertEqual(timezone.localtime(self.general.venta_desde).hour, 9)
        self.assertEqual(self.general.etapas.get().precio, 9000)
        self.assertContains(self.client.get(url), 'value="2027-01-10T09:30"')


class CortesiasTests(ComprasTestCase):
    def test_no_cobran_tienen_cupo_y_registran_quien(self):
        self.evento.cupo_cortesias = 2
        self.evento.save()
        self.client.force_login(self.admin)
        regalar = lambda n: self.client.post(reverse("orders:create"), {
            "evento": self.evento.id, "email": "prensa@x.cl", f"cantidad_{self.vip.id}": n, "cortesia": "on", "enviar": "on",
        })
        regalar(2)
        orden = Orden.objects.get()
        self.assertEqual((orden.total, orden.medio_pago, orden.creada_por), (0, "cortesia", self.admin))
        self.assertEqual(len(mail.outbox), 1)
        regalar(1)
        self.assertEqual(Orden.objects.count(), 1)


class DespuesDeComprarTests(ComprasTestCase):
    def setUp(self):
        super().setUp()
        self.orden = self.orden_pagada((self.general, 2), comprador_nombre="Ana")
        self.ticket = self.orden.tickets.order_by("id").first()

    def url(self, vista, ticket=None):
        return reverse(f"orders:{vista}", args=[(ticket or self.ticket).code])

    def test_el_correo_lleva_los_tickets_y_se_reintenta(self):
        self.pagar((self.general, 1))
        orden = Orden.objects.first()
        self.aprobar(orden)
        with mock.patch("orders.services.correo.EmailMessage.send", side_effect=OSError):
            with self.assertLogs("orders.services.correo", "ERROR"):
                self.volver(token_ws=orden.webpay_token)
        orden.refresh_from_db()
        self.assertEqual((orden.estado, orden.correo_estado), ("pagada", "pendiente"))
        call_command("revisar_ordenes", stdout=io.StringIO())
        call_command("revisar_ordenes", stdout=io.StringIO())
        orden.refresh_from_db()
        self.assertEqual((orden.correo_estado, len(mail.outbox)), ("enviado", 1))
        nombre, contenido, _ = mail.outbox[0].attachments[0]
        self.assertTrue(nombre.endswith(".pdf") and contenido.startswith(b"%PDF"))

    def test_poner_nombre(self):
        self.client.post(self.url("ticket-nombre"), {"nombre": "  Pía   Soto "})
        self.assertContains(self.client.get(self.url("public-ticket")), "Pía Soto")

    def test_traspasar_mata_el_codigo_anterior(self):
        self.client.post(self.url("ticket-traspasar"), {"nombre": "Pía", "email": "Pia@x.cl"})
        self.ticket.refresh_from_db()
        nuevo = self.ticket.replaced_by
        self.assertEqual((self.ticket.estado, nuevo.asistente_email, nuevo.precio), ("anulado", "pia@x.cl", 15000))
        self.assertEqual(mail.outbox[0].to, ["pia@x.cl"])
        self.assertIn(str(nuevo.code), mail.outbox[0].body)
        self.assertNotContains(self.client.get(self.url("public-ticket")), "data:image")
        # Quien compró ya no ve el código nuevo
        r = self.client.get(reverse("orders:public-checkout-success", args=[self.orden.codigo]))
        self.assertContains(r, "Traspasada a Pía")
        self.assertNotContains(r, str(nuevo.code))
        comprador = self.crear_usuario("comprador@x.cl", email_verificado=True)
        pia = self.crear_usuario("pia@x.cl", email_verificado=True)
        self.assertEqual((nuevo.es_de(comprador), nuevo.es_de(pia)), (False, True))

    def test_cuando_no_se_puede_traspasar(self):
        datos = {"nombre": "P", "email": "p@x.cl"}
        Ticket.objects.filter(pk=self.ticket.pk).update(estado="quemado")
        self.client.post(self.url("ticket-traspasar"), datos)
        otro = self.orden.tickets.get(estado="disponible")
        self.evento.permite_traspaso = False
        self.evento.save()
        self.client.post(self.url("ticket-traspasar", otro), datos)
        self.assertEqual(Ticket.objects.count(), 2)

    def test_recuperar_no_revela_quien_compro(self):
        url = reverse("orders:public-recuperar")
        paginas = [self.client.post(url, {"email": e}).content.decode().split("<main")[1].split("</main")[0]
                   for e in ("COMPRADOR@x.cl", "nadie@x.cl")]
        self.assertEqual(*paginas)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(str(self.orden.codigo), mail.outbox[0].body)


class PuertaTests(ComprasTestCase):
    def setUp(self):
        super().setUp()
        self.ticket = self.orden_pagada((self.general, 1), comprador_nombre="Ana Rojas").tickets.get()
        self.puerta = AccessPoint.objects.create(cuenta=self.cuenta, nombre="Norte")
        self.sur = AccessPoint.objects.create(cuenta=self.cuenta, nombre="Sur")
        AccessRole.objects.create(access_point=self.puerta, usuario=self.staff)
        self.client.force_login(self.staff)

    def validar(self, puerta=None):
        return self.client.post(reverse("orders:validate", args=[self.ticket.code]), {"puerta": puerta.id if puerta else ""})

    def test_cada_quien_en_su_puerta(self):
        r = self.client.get(reverse("orders:validator"))
        self.assertEqual(list(r.context["puertas"]), [self.puerta])
        for puerta in (None, self.sur):
            self.assertEqual(self.validar(puerta).json()["error"], "NO_GATE")
        self.assertEqual(self.validar(self.puerta).json()["nombre"], "Ana Rojas")
        self.assertEqual(ValidationLog.objects.get().access_point, self.puerta)

    def test_contador_y_busqueda_sin_datos_de_mas(self):
        self.validar(self.puerta)
        self.evento.cupo = 50
        self.evento.save()
        self.assertEqual(self.client.get(reverse("orders:contador")).json()["eventos"], [
            {"nombre": "Feria", "ingresados": 1, "esperados": 1, "aforo": 50}
        ])
        buscar = lambda q: self.client.get(reverse("orders:buscar-asistente"), {"q": q})
        for q in ("rojas", "comprador@", f"#{self.ticket.orden_id}"):
            r = buscar(q)
            self.assertEqual(r.json()["tickets"][0]["correo"], "co***@x.cl")
            self.assertNotContains(r, str(self.ticket.code))
        self.assertEqual(buscar("ro").json()["tickets"], [])
        self.client.force_login(self.admin_b)
        self.assertEqual(buscar("rojas").json()["tickets"], [])

    def test_ingreso_a_mano(self):
        url = reverse("orders:validate-manual", args=[self.ticket.id])
        self.assertTrue(self.client.post(url, {"puerta": self.puerta.id}).json()["ok"])
        self.assertEqual(self.validar(self.puerta).json()["error"], "ALREADY_USED")
        self.assertEqual(ValidationLog.objects.last().note, "MANUAL")
        self.client.force_login(self.admin_b)
        self.assertEqual(self.client.post(url).status_code, 403)

    def test_el_admin_reparte_las_puertas(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("orders:puerta-editar", args=[self.sur.id]), {"staff": [self.staff.id, self.admin_b.id]})
        self.assertEqual(list(self.sur.roles.values_list("usuario", flat=True)), [self.staff.id])
        self.client.post(reverse("orders:puerta-editar", args=[self.sur.id]), {"accion": "quitar"})
        self.sur.refresh_from_db()
        self.assertFalse(self.sur.activo)


class DevolucionesTests(ComprasTestCase):
    def setUp(self):
        super().setUp()
        parche = mock.patch("orders.services.devoluciones.wb")
        self.refund = parche.start().return_value.refund
        self.addCleanup(parche.stop)
        self.refund.return_value = {"type": "NULLIFIED", "response_code": 0, "authorization_code": "99"}
        self.cuenta.comision_porcentaje = 10
        self.cuenta.save()
        DiscountCode.objects.create(
            cuenta=self.cuenta, evento=self.evento, nombre="d", codigo="D", monto_descuento=10000, usos_maximos=9
        )
        self.orden = self.orden_pagada((self.general, 3), promo_code="D")  # 45.000 - 10.000
        Orden.objects.update(webpay_token="tok")
        self.tickets = list(self.orden.tickets.all())
        self.client.force_login(self.admin)

    def devolver(self, *tickets, motivo="No puede ir"):
        return self.client.post(
            reverse("orders:devolver", args=[self.orden.id]), {"tickets": [t.id for t in tickets], "motivo": motivo}, follow=True
        )

    def test_de_a_una_cuadra_al_peso_y_libera_cupo(self):
        self.general.cupo = 3
        self.general.save()
        for t in self.tickets:
            self.devolver(t)
        self.assertEqual([c.args[1] for c in self.refund.call_args_list], [11666, 11666, 11668])
        self.orden.refresh_from_db()
        self.assertEqual(self.orden.estado, "devuelta")
        l = liquidacion(self.evento)
        self.assertEqual((l["bruto"], l["descuentos"], l["devoluciones"], l["comision"], l["neto"]), (45000, 10000, 35000, 0, 0))
        self.assertTrue(self.reservar((self.general, 3)))

    def test_sin_entradas_vigentes_no_ofrece_devolver_ni_enviar(self):
        url = reverse("orders:detail", args=[self.orden.pk])
        r = self.client.get(url)
        self.assertContains(r, "Enviar todos los tickets</button>")
        self.assertContains(r, reverse("orders:devolver", args=[self.orden.pk]))
        self.orden.tickets.update(estado="anulado")
        r = self.client.get(url)
        self.assertNotContains(r, "Enviar todos los tickets</button>")
        self.assertNotContains(r, reverse("orders:devolver", args=[self.orden.pk]))

    def test_liquidacion_con_comision(self):
        self.devolver(self.tickets[0])
        l = liquidacion(self.evento)
        self.assertEqual((l["devoluciones"], l["comision"], l["neto"]), (11666, 2333, 21001))
        for vista in ("event-financial-report", "event-analytics"):
            self.assertContains(self.client.get(reverse(f"orders:{vista}", args=[self.evento.id])), "$21.001")

    def test_webpay_dice_que_no(self):
        for caso in ({"side_effect": TransbankError("no")}, {"side_effect": None, "return_value": {"type": "NULLIFIED", "response_code": -98}}):
            self.refund.configure_mock(**caso)
            self.devolver(self.tickets[0])
        self.assertEqual(set(Devolucion.objects.values_list("estado", flat=True)), {"fallida"})
        self.assertEqual(self.orden.tickets.filter(estado="disponible").count(), 3)

    def test_sin_respuesta_no_se_paga_dos_veces(self):
        self.refund.side_effect = OSError
        with self.assertLogs("orders.services.devoluciones", "ERROR"):
            self.devolver(self.tickets[0])
        self.devolver(self.tickets[0])
        self.assertEqual(self.refund.call_count, 1)
        d = Devolucion.objects.get()
        self.client.post(reverse("orders:devolucion-resolver", args=[d.id]), {"resultado": "hecha"})
        self.tickets[0].refresh_from_db()
        self.assertEqual(self.tickets[0].estado, "anulado")

    def test_lo_usado_no_se_devuelve_ni_sin_motivo_ni_desde_otra_cuenta(self):
        Ticket.objects.filter(pk=self.tickets[0].pk).update(estado="quemado")
        self.devolver(self.tickets[0])
        self.devolver(self.tickets[1], motivo=" ")
        self.client.force_login(self.admin_b)
        self.assertEqual(self.devolver(self.tickets[1]).status_code, 404)
        self.refund.assert_not_called()

    def test_cancelar_el_evento(self):
        self.tickets[0].asistente_email = "otra@x.cl"
        self.tickets[0].save()
        url = reverse("orders:evento-avisos", args=[self.evento.id])
        self.client.post(url, {"accion": "devolver"})
        self.refund.assert_not_called()  # el evento sigue activo

        r = self.client.post(reverse("events:edit", args=[self.evento.id]), {
            "nombre": "Feria", "estado": "cancelado", "max_por_persona": 10,
        })
        self.assertRedirects(r, url)
        self.client.post(url, {"accion": "avisar", "asunto": "Se canceló", "mensaje": "Lo sentimos"})
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ["comprador@x.cl", "otra@x.cl"])
        self.assertFalse(AvisoEnvio.objects.exclude(estado="enviado").exists())
        self.client.post(url, {"accion": "devolver"})
        self.client.post(url, {"accion": "devolver"})
        self.refund.assert_called_once_with("tok", 35000)


class AsistentesTests(ComprasTestCase):
    def test_lista_y_busqueda(self):
        self.orden_pagada((self.general, 1), comprador_nombre="Ana Rojas")
        self.orden_pagada((self.general, 1), email="luis@x.cl", comprador_nombre="Luis")
        url = reverse("orders:asistentes", args=[self.evento.id])
        self.client.force_login(self.admin)
        r = self.client.get(url, {"q": "rojas"})
        self.assertContains(r, "Ana Rojas")
        self.assertNotContains(r, "Luis")
        self.client.force_login(self.admin_b)
        self.assertEqual(self.client.get(url).status_code, 404)


class DiaTests(ComprasTestCase):
    def test_el_contador_solo_muestra_lo_de_hoy(self):
        self.client.force_login(self.staff)
        for inicio, fin, n in [(date(2020, 1, 1), None, 0), (timezone.localdate() - timedelta(days=1), timezone.localdate() + timedelta(days=1), 1)]:
            self.evento.fecha_inicio, self.evento.fecha_termino = inicio, fin
            self.evento.save()
            self.assertEqual(len(self.client.get(reverse("orders:contador")).json()["eventos"]), n)
