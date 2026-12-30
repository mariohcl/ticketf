import csv
import datetime
import io
from datetime import timedelta
from unittest import mock

from django.core import mail
from django.core.management import call_command
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from core.pruebas import BaseTestCase
from events.models import Evento
from orders.models import Orden, SharedPurchaseCode, Ticket, ValidationLog
from orders.services.acceso import registrar_ingreso
from orders.services.checkout import crear_orden_pendiente, finalizar_pago_y_generar_codigo
from tickets.models import DiscountCode, TipoTicket


class ComprasTestCase(BaseTestCase):
    def setUp(self):
        parche = mock.patch("orders.views_public.wb")
        self.webpay = parche.start().return_value
        self.addCleanup(parche.stop)
        self.webpay.create.side_effect = lambda **k: {
            "token": f"tok-{k['buy_order']}", "url": "https://webpay.test/pagar"
        }

    def items(self, *pares):
        return [{"tipo_ticket_id": t.id, "cantidad": n} for t, n in pares]

    def reservar(self, *pares, codigo="", cliente=None, **extra):
        """Aparta las entradas. Devuelve la orden, o None si no se pudo."""
        antes = set(Orden.objects.values_list("pk", flat=True))
        self.respuesta = (cliente or self.client).post(
            reverse("orders:public-checkout-reservar", args=["feria"]),
            {**{f"cantidad_{t.id}": n for t, n in pares}, "promo_code": codigo, **extra},
        )
        return Orden.objects.exclude(pk__in=antes).first()

    def pagar(self, *pares, codigo="", email="comprador@x.cl", cliente=None, **extra):
        orden = self.reservar(*pares, codigo=codigo, cliente=cliente)
        if not orden:
            return self.respuesta
        return self.enviar_datos(orden, email=email, cliente=cliente, **extra)

    def enviar_datos(self, orden, email="comprador@x.cl", cliente=None, **extra):
        return (cliente or self.client).post(
            reverse("orders:public-checkout-pay", args=[orden.codigo]), {"email": email, "nombre": "Ana Rojas", **extra}
        )

    def volver(self, metodo="get", cliente=None, **datos):
        cliente = cliente or self.client
        return getattr(cliente, metodo)(reverse("orders:webpay-return", args=["feria"]), datos)

    def aprobar(self, orden, **cambios):
        self.webpay.commit.side_effect = None
        self.webpay.commit.return_value = {
            "response_code": 0, "status": "AUTHORIZED", "amount": orden.total,
            "buy_order": orden.buy_order, "authorization_code": "1213",
            "card_detail": {"card_number": "6623"}, **cambios,
        }

    def orden_pagada(self, *pares, email="comprador@x.cl", **extra):
        orden = crear_orden_pendiente(
            evento=self.evento, comprador_email=email, items=self.items(*pares), **extra
        )
        finalizar_pago_y_generar_codigo(orden, medio_pago="webpay")
        return orden


class CobroTests(ComprasTestCase):
    def test_cobra_lo_elegido(self):
        r = self.pagar((self.general, 2), (self.vip, 1))
        orden = Orden.objects.get()
        self.assertEqual(self.webpay.create.call_args.kwargs["amount"], 80000)
        self.assertEqual((orden.estado, orden.total), ("pendiente", 80000))
        self.assertEqual(Ticket.objects.count(), 0)
        self.assertRedirects(
            r, f"https://webpay.test/pagar?token_ws={orden.webpay_token}", fetch_redirect_response=False
        )

    def test_ignora_montos_del_navegador(self):
        self.pagar((self.vip, 1), total="1", discount="49999", precio_unitario="1")
        self.assertEqual(self.webpay.create.call_args.kwargs["amount"], 50000)

    def test_aplica_el_descuento(self):
        DiscountCode.objects.create(
            cuenta=self.cuenta, evento=self.evento, nombre="d", codigo="MENOS5", monto_descuento=5000
        )
        self.pagar((self.general, 1), codigo="menos5")
        orden = Orden.objects.get()
        self.assertEqual((orden.subtotal, orden.descuento, orden.total), (15000, 5000, 10000))
        self.aprobar(orden)
        self.volver(token_ws=orden.webpay_token)
        self.assertEqual(DiscountCode.objects.get().usos_actuales, 1)

    def test_un_codigo_de_un_uso_no_sirve_para_dos_compras_a_la_vez(self):
        DiscountCode.objects.create(
            cuenta=self.cuenta, evento=self.evento, nombre="d", codigo="UNO", monto_descuento=5000
        )
        self.assertTrue(self.reservar((self.general, 1), codigo="UNO"))
        self.assertIsNone(self.reservar((self.general, 1), codigo="UNO", cliente=Client()))
        # La misma persona sí puede reintentar: su reserva nueva suelta la anterior
        self.assertTrue(self.reservar((self.general, 1), codigo="UNO"))
        self.assertEqual(Orden.objects.filter(estado="pendiente").count(), 1)
        # Si nadie paga, el código se libera
        Orden.objects.update(reserva_hasta=timezone.now() - timedelta(hours=1))
        self.assertTrue(self.reservar((self.general, 1), codigo="UNO", cliente=Client()))

    def test_rechaza_selecciones_invalidas(self):
        ajeno = TipoTicket.objects.create(
            evento=Evento.objects.create(cuenta=self.otra_cuenta, nombre="Otro", estado="activo"),
            nombre="Ajeno", precio=1,
        )
        apagado = TipoTicket.objects.create(evento=self.evento, nombre="Apagado", precio=1, activo=False)
        auto = TipoTicket.objects.create(evento=self.evento, nombre="Auto", precio=1, is_parking=True)
        for par in [
            (ajeno, 1), (apagado, 1), (auto, 2), (self.general, 11), (self.general, -1), (self.general, 0),
            (self.general, "x"), (self.general, ""), (self.general, "9" * 30),
        ]:
            with self.subTest(par=par):
                self.assertIsNone(self.reservar(par))
                self.assertEqual(self.respuesta.status_code, 302)
        r = self.client.post(reverse("orders:public-checkout-reservar", args=["feria"]), {"cantidad_x": 1})
        self.assertEqual((r.status_code, Orden.objects.count()), (302, 0))

    def test_si_webpay_no_responde_no_quedan_tickets(self):
        self.webpay.create.side_effect = OSError
        with self.assertLogs("orders.views_public", "ERROR"):
            r = self.pagar((self.general, 1))
        self.assertContains(r, "No se completó el pago")
        self.assertEqual((Orden.objects.get().estado, Ticket.objects.count()), ("rechazada", 0))

    def test_no_se_vende_lo_que_no_esta_a_la_venta(self):
        reservada = self.reservar((self.general, 1))
        for estado, cuenta in [("borrador", "activa"), ("cancelado", "activa"), ("activo", "suspendida")]:
            with self.subTest(estado=estado, cuenta=cuenta):
                self.evento.estado, self.cuenta.estado = estado, cuenta
                self.evento.save(); self.cuenta.save()
                self.assertIsNone(self.reservar((self.general, 1)))
                self.assertEqual(self.respuesta.status_code, 404)
                self.assertEqual(self.enviar_datos(reservada).status_code, 404)
                for vista in ["public-event", "public-checkout-step1"]:
                    self.assertEqual(self.client.get(reverse(f"orders:{vista}", args=["feria"])).status_code, 404)
                for portada in ["orders:public-home", "public:home"]:
                    self.assertNotContains(self.client.get(reverse(portada)), "Feria")

    def test_pide_los_datos_justos(self):
        auto = TipoTicket.objects.create(evento=self.evento, nombre="Auto", precio=1000, is_parking=True)
        orden = self.reservar((self.general, 1), (auto, 1))
        for malo in [{"email": "x"}, {"nombre": ""}, {"patente": ""}, {"patente": "1"}]:
            self.enviar_datos(orden, **{"patente": "AB-CD 12", **malo})
            self.webpay.create.assert_not_called()
        self.enviar_datos(orden, patente="ab-cd 12")
        orden.refresh_from_db()
        self.assertEqual((orden.comprador_nombre, orden.patente), ("Ana Rojas", "ABCD12"))


class EntradasGratisTests(ComprasTestCase):
    def api(self, *pares, **extra):
        return self.client.post(
            reverse("orders:public-checkout-create"),
            {"evento_slug": "feria", "items": self.items(*pares), "buyer": {"email": "a@x.cl"}, **extra},
            content_type="application/json",
        )

    def test_la_api_no_entrega_tickets_pagados(self):
        for pares in [[(self.vip, 5)], [(self.gratis, 1), (self.general, 1)]]:
            self.assertEqual(self.api(*pares).status_code, 400)
        self.assertEqual((Orden.objects.count(), Ticket.objects.count()), (0, 0))

    def test_la_api_entrega_los_gratuitos(self):
        r = self.api((self.gratis, 2))
        self.assertEqual(r.status_code, 201)
        self.assertContains(self.client.get(r.json()["success_url"]), "Gratis")
        self.assertEqual(Orden.objects.get().medio_pago, "gratis")

    def test_la_api_exige_csrf(self):
        r = Client(enforce_csrf_checks=True).post(
            reverse("orders:public-checkout-create"), {}, content_type="application/json"
        )
        self.assertEqual(r.status_code, 403)

    def test_una_compra_gratuita_no_pasa_por_webpay(self):
        self.pagar((self.gratis, 1))
        self.webpay.create.assert_not_called()
        self.assertEqual(Ticket.objects.count(), 1)


class CodigoCompartidoTests(ComprasTestCase):
    def test_apagado_por_defecto(self):
        orden = self.orden_pagada((self.general, 5))
        self.assertFalse(orden.shared_codes.exists())

    def test_apagado_no_acepta_codigos_antiguos(self):
        orden = self.orden_pagada((self.general, 1))
        sc = SharedPurchaseCode.objects.create(orden=orden, evento=self.evento, max_uses=4)
        self.pagar((self.general, 1), codigo=sc.code)
        self.assertEqual(Orden.objects.count(), 1)

    def test_encendido_regala_y_no_se_encadena(self):
        self.evento.codigo_compartido = True
        self.evento.save()
        sc = self.orden_pagada((self.general, 4)).shared_codes.get()
        self.assertEqual(sc.max_uses, 3)

        self.pagar((self.general, 3), codigo=sc.code)
        nueva = Orden.objects.first()
        self.assertEqual((nueva.estado, nueva.total), ("pagada", 0))
        self.assertFalse(nueva.shared_codes.exists())
        sc.refresh_from_db()
        self.assertEqual(sc.remaining_uses, 0)


class RetornoWebpayTests(ComprasTestCase):
    def setUp(self):
        super().setUp()
        self.pagar((self.general, 2))
        self.orden = Orden.objects.get()

    def test_aprobado_sin_sesion(self):
        """La persona vuelve en otro navegador o perdió la sesión: igual recibe sus tickets."""
        self.aprobar(self.orden)
        r = self.volver(cliente=Client(), token_ws=self.orden.webpay_token)
        self.orden.refresh_from_db()
        self.assertRedirects(r, reverse("orders:public-checkout-success", args=[self.orden.codigo]))
        self.assertEqual(self.orden.estado, "pagada")
        self.assertEqual((self.orden.authorization_code, self.orden.card_last4), ("1213", "6623"))
        self.assertEqual(self.orden.tickets.count(), 2)
        self.assertIn(str(self.orden.codigo), mail.outbox[0].body)

    def test_recargar_no_duplica(self):
        self.aprobar(self.orden)
        for _ in range(3):
            r = self.volver(token_ws=self.orden.webpay_token)
            self.assertRedirects(r, reverse("orders:public-checkout-success", args=[self.orden.codigo]))
        self.assertEqual((Orden.objects.count(), Ticket.objects.count(), len(mail.outbox)), (1, 2, 1))

    def test_confirmar_dos_veces_emite_una(self):
        copia = Orden.objects.get()
        self.assertTrue(finalizar_pago_y_generar_codigo(self.orden, medio_pago="webpay"))
        self.assertFalse(finalizar_pago_y_generar_codigo(copia, medio_pago="webpay"))
        self.assertEqual(Ticket.objects.count(), 2)

    def test_si_ya_estaba_confirmado_consulta_el_estado(self):
        self.aprobar(self.orden)
        self.webpay.status.return_value = self.webpay.commit.return_value
        self.webpay.commit.side_effect = RuntimeError("ya confirmada")
        with self.assertLogs("orders.views_public", "WARNING"):
            self.volver(token_ws=self.orden.webpay_token)
        self.assertEqual(self.orden.tickets.count(), 2)

    def test_monto_u_orden_distintos_no_emiten(self):
        for cambio in [{"amount": 1}, {"buy_order": "OTRA"}]:
            with self.subTest(cambio=cambio), self.assertLogs("orders.services.pagos", "ERROR"):
                self.aprobar(self.orden, **cambio)
                r = self.volver(token_ws=self.orden.webpay_token)
                self.assertContains(r, f"#{self.orden.id}")
        self.assertEqual(Ticket.objects.count(), 0)

    def test_rechazado(self):
        self.aprobar(self.orden, response_code=-1, status="FAILED")
        r = self.volver(token_ws=self.orden.webpay_token)
        self.orden.refresh_from_db()
        self.assertContains(r, "rechazado")
        self.assertEqual((self.orden.estado, Ticket.objects.count()), ("rechazada", 0))

    def test_anulado_por_la_persona(self):
        for metodo in ["get", "post"]:
            r = self.volver(metodo, TBK_TOKEN=self.orden.webpay_token, TBK_ORDEN_COMPRA=self.orden.buy_order)
            self.assertContains(r, "Anulaste el pago")
            self.assertContains(r, "Reintentar")
        self.orden.refresh_from_db()
        self.assertEqual(self.orden.estado, "anulada")
        self.webpay.commit.assert_not_called()

    def test_tiempo_agotado(self):
        self.assertContains(self.volver(TBK_ORDEN_COMPRA=self.orden.buy_order), "Se acabó el tiempo")

    def test_token_desconocido(self):
        self.assertContains(self.volver(token_ws="inventado"), "No encontramos la compra")
        self.webpay.commit.assert_not_called()

    def test_anular_no_afecta_una_orden_pagada(self):
        finalizar_pago_y_generar_codigo(self.orden, medio_pago="webpay")
        self.volver(TBK_TOKEN=self.orden.webpay_token)
        self.orden.refresh_from_db()
        self.assertEqual(self.orden.estado, "pagada")


class PrivacidadDeOrdenesTests(ComprasTestCase):
    def test_el_numero_de_orden_no_abre_nada(self):
        orden = self.orden_pagada((self.general, 1))
        for url in [f"/orders/public/checkout/success/{orden.id}/", f"/orders/public/checkout/{orden.id}/pdf/"]:
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_el_enlace_secreto_si(self):
        orden = self.orden_pagada((self.general, 1))
        self.assertContains(
            self.client.get(reverse("orders:public-checkout-success", args=[orden.codigo])), "comprador@x.cl"
        )
        pdf = self.client.get(reverse("orders:public-order-pdf", args=[orden.codigo]))
        self.assertTrue(pdf.content.startswith(b"%PDF"))

    def test_una_orden_sin_pagar_no_se_muestra(self):
        self.pagar((self.general, 1))
        codigo = Orden.objects.get().codigo
        for vista in ["public-checkout-success", "public-order-pdf"]:
            self.assertEqual(self.client.get(reverse(f"orders:{vista}", args=[codigo])).status_code, 404)

    def test_el_nombre_del_perfil_no_inserta_codigo(self):
        self.client.force_login(self.sin_rol)
        self.sin_rol.first_name = "</script><script>alert(1)</script>"
        self.sin_rol.save()
        orden = self.reservar((self.general, 1))
        r = self.client.get(reverse("orders:public-checkout-step3", args=[orden.codigo]))
        self.assertNotContains(r, "<script>alert(1)")


class ValidadorTests(ComprasTestCase):
    def setUp(self):
        super().setUp()
        self.ticket = self.orden_pagada((self.general, 1)).tickets.get()

    def validar(self, user, code=None):
        self.client.logout()
        if user:
            self.client.force_login(user)
        return self.client.post(reverse("orders:validate", args=[code or self.ticket.code]))

    def test_entra_una_vez(self):
        self.assertEqual(self.validar(self.staff).status_code, 200)
        r = self.validar(self.staff)
        self.assertEqual((r.status_code, r.json()["error"]), (409, "ALREADY_USED"))

    def test_anulado_no_entra(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("orders:ticket-cancel", args=[self.ticket.id]))
        self.assertEqual(self.validar(self.staff).json()["error"], "CANCELLED")
        self.assertEqual(ValidationLog.objects.first().result, "CANCELLED")

    def test_al_reemitir_solo_entra_el_nuevo(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("orders:ticket-reissue", args=[self.ticket.id]))
        self.ticket.refresh_from_db()
        self.assertFalse(self.validar(self.staff).json()["ok"])
        self.assertTrue(self.validar(self.staff, self.ticket.replaced_by.code).json()["ok"])

    def test_sin_permiso_no_valida(self):
        for user in [None, self.sin_rol]:
            r = self.validar(user)
            self.assertEqual((r.status_code, r.json()["error"]), (403, "NO_ACCESS"))
        r = self.validar(self.admin_b)
        self.assertEqual(r.json(), {"ok": False, "error": "ACCOUNT_MISMATCH"})
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.estado, "disponible")

    def test_orden_sin_pagar_no_entra(self):
        Orden.objects.update(estado="devuelta")
        self.assertEqual(self.validar(self.staff).json()["error"], "ORDER_NOT_PAID")

    def test_un_qr_cualquiera_no_da_error(self):
        self.assertEqual(self.validar(self.staff, "hola").status_code, 404)


class PanelTests(ComprasTestCase):
    def test_crear_orden_con_datos_invalidos(self):
        self.client.force_login(self.admin)
        campo = f"cantidad_{self.general.id}"
        base = {"evento": self.evento.id, "email": "a@x.cl"}
        for datos in [{}, base, {**base, campo: "-1"}, {**base, campo: "x"}, {**base, campo: "999"}, {**base, campo: "1", "email": ""}]:
            with self.subTest(datos=datos):
                self.assertEqual(self.client.post(reverse("orders:create"), datos).status_code, 302)
                self.assertEqual(Orden.objects.count(), 0)
        self.client.post(reverse("orders:create"), {**base, campo: "2", f"cantidad_{self.vip.id}": ""})
        orden = Orden.objects.get()
        self.assertEqual((orden.estado, orden.medio_pago, orden.tickets.count()), ("pagada", "manual", 2))
        self.assertContains(self.client.get(reverse("orders:detail", args=[orden.id])), "Creada en el panel")

    def test_reporte_financiero_solo_de_la_cuenta(self):
        url = reverse("orders:event-financial-report", args=[self.evento.id])
        self.assertEqual(self.client.get(url).status_code, 302)
        for user, esperado in [(self.sin_rol, 302), (self.admin_b, 404), (self.admin, 200)]:
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, esperado)

    def test_reporte_financiero_usa_lo_cobrado(self):
        DiscountCode.objects.create(
            cuenta=self.cuenta, evento=self.evento, nombre="d", codigo="D", monto_descuento=5000
        )
        self.orden_pagada((self.general, 2), promo_code="D")
        self.general.precio = 99000
        self.general.save()
        self.client.force_login(self.admin)
        c = self.client.get(reverse("orders:event-financial-report", args=[self.evento.id])).context
        self.assertEqual((c["total_bruto"], c["descuentos_totales"], c["total_neto"]), (30000, 5000, 25000))


class ReglasDeAccesoTests(ComprasTestCase):
    """El evento dura del 10 al 12 de marzo de 2027."""

    def setUp(self):
        super().setUp()
        self.evento.fecha_inicio = datetime.date(2027, 3, 10)
        self.evento.fecha_termino = datetime.date(2027, 3, 12)
        self.evento.save()

    def ticket(self, **tipo):
        t = TipoTicket.objects.create(evento=self.evento, nombre=f"T{TipoTicket.objects.count()}", precio=1, **tipo)
        return self.orden_pagada((t, 1)).tickets.get()

    def entrar(self, ticket, dia, hora=12):
        momento = datetime.datetime(2027, 3, dia, hora, tzinfo=timezone.get_default_timezone())
        with mock.patch("django.utils.timezone.now", return_value=momento):
            return registrar_ingreso(Ticket.objects.select_related("tipo", "evento", "orden").get(pk=ticket.pk))

    def test_dia_fijo(self):
        t = self.ticket(access_policy="un_dia", valid_day=datetime.date(2027, 3, 11))
        self.assertEqual(self.entrar(t, 10), "TOO_EARLY")
        self.assertEqual(self.entrar(t, 12), "EXPIRED")
        self.assertIsNone(self.entrar(t, 11))
        self.assertEqual(self.entrar(t, 11, 15), "ALREADY_USED")

    def test_un_dia_a_eleccion(self):
        t = self.ticket(access_policy="un_dia", reentry_rule="ilimitado")
        self.assertEqual(self.entrar(t, 9), "TOO_EARLY")
        self.assertIsNone(self.entrar(t, 11))
        self.assertIsNone(self.entrar(t, 11, 18))
        self.assertEqual(self.entrar(t, 12), "ALREADY_USED")

    def test_todos_los_dias_una_vez_por_dia(self):
        t = self.ticket(access_policy="todos_los_dias")
        for dia in (10, 11, 12):
            self.assertIsNone(self.entrar(t, dia))
            self.assertEqual(self.entrar(t, dia, 15), "ALREADY_USED")
        self.assertEqual(self.entrar(t, 13), "EXPIRED")
        t.refresh_from_db()
        self.assertEqual((t.ingresos, t.used_at.astimezone().day), (3, 10))

    def test_la_madrugada_es_del_dia_anterior(self):
        t = self.ticket(access_policy="un_dia", valid_day=datetime.date(2027, 3, 11), reentry_rule="ilimitado")
        self.assertIsNone(self.entrar(t, 11, 23))
        self.assertIsNone(self.entrar(t, 12, 3))
        self.assertEqual(self.entrar(t, 12, 6), "EXPIRED")

    def test_evento_cancelado(self):
        t = self.ticket()
        self.evento.estado = "cancelado"
        self.evento.save()
        self.assertEqual(self.entrar(t, 10), "EVENT_CANCELLED")

    def test_dos_lectores_a_la_vez(self):
        t = self.ticket()
        copias = [Ticket.objects.select_related("tipo", "evento", "orden").get(pk=t.pk) for _ in range(2)]
        momento = datetime.datetime(2027, 3, 10, 12, tzinfo=timezone.get_default_timezone())
        with mock.patch("django.utils.timezone.now", return_value=momento):
            self.assertEqual([registrar_ingreso(c) for c in copias], [None, "ALREADY_USED"])


class AnaliticaTests(ComprasTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        self.tickets = list(self.orden_pagada((self.general, 4)).tickets.all())

    def url(self, vista):
        return reverse(f"orders:{vista}", args=[self.evento.id])

    def test_los_canvas_que_usa_el_script_existen(self):
        import re
        html = self.client.get(self.url("event-analytics")).content.decode()
        usados = set(re.findall(r"getElementById\([\"'](chart\w+)", html))
        self.assertTrue(usados)
        for id_ in usados:
            self.assertIn(f'<canvas id="{id_}"', html)

    def test_la_asistencia_no_cuenta_los_anulados(self):
        Ticket.objects.filter(pk=self.tickets[0].pk).update(estado="anulado")
        Ticket.objects.filter(pk=self.tickets[1].pk).update(estado="quemado", used_at=timezone.now())
        resumen = self.client.get(self.url("event-summary-data")).json()["resumen"]
        self.assertEqual(resumen, {"emitidos": 4, "validados": 1, "anulados": 1, "asistencia": 33.33})
        self.assertTrue(self.client.get(self.url("event-report-pdf")).content.startswith(b"%PDF"))

    def test_fechas_mal_escritas_se_ignoran(self):
        for fecha in ["hola", "2027-13-45", ""]:
            for url in [reverse("orders:list"), self.url("orders-by-event"), self.url("event-summary-data")]:
                with self.subTest(fecha=fecha, url=url):
                    self.assertEqual(self.client.get(url, {"desde": fecha, "hasta": fecha}).status_code, 200)

    def test_csv_con_valores_peligrosos(self):
        self.general.nombre = '=1+1,"x"\nñ'
        self.general.save()
        crudo = b"".join(self.client.get(self.url("event-export-csv")).streaming_content).decode("utf-8-sig")
        filas = list(csv.reader(io.StringIO(crudo)))
        self.assertEqual({len(f) for f in filas}, {11})
        self.assertEqual(filas[1][1], '\'=1+1,"x"\nñ')


class RevisarOrdenesTests(ComprasTestCase):
    def setUp(self):
        super().setUp()
        parche = mock.patch("orders.management.commands.revisar_ordenes.wb")
        self.estado = parche.start().return_value.status
        self.addCleanup(parche.stop)
        self.pagar((self.general, 1))
        Orden.objects.update(reserva_hasta=timezone.now() - timedelta(minutes=30))
        self.orden = Orden.objects.get()

    def revisar(self):
        call_command("revisar_ordenes", stdout=io.StringIO())
        self.orden.refresh_from_db()
        return self.orden.estado, self.orden.tickets.count()

    def test_entrega_lo_pagado_una_vez(self):
        self.aprobar(self.orden)
        self.estado.return_value = self.webpay.commit.return_value
        self.assertEqual(self.revisar(), ("pagada", 1))
        self.assertEqual(self.revisar(), ("pagada", 1))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(f"http://127.0.0.1:8000/orders/public/checkout/success/{self.orden.codigo}", mail.outbox[0].body)

    def test_vence_lo_que_no_se_pago(self):
        self.estado.return_value = {"status": "INITIALIZED"}
        self.assertEqual(self.revisar(), ("vencida", 0))

    def test_sin_respuesta_queda_pendiente(self):
        self.estado.side_effect = OSError
        with self.assertLogs("orders.management.commands.revisar_ordenes", "WARNING"):
            self.assertEqual(self.revisar(), ("pendiente", 0))

    def test_no_toca_las_recientes(self):
        Orden.objects.update(reserva_hasta=timezone.now())
        self.assertEqual(self.revisar(), ("pendiente", 0))


class MaximoPorPersonaTests(ComprasTestCase):
    def test_suma_todas_sus_compras(self):
        self.evento.max_por_persona = 4
        self.evento.save()
        self.orden_pagada((self.general, 3))
        self.pagar((self.general, 2), email="COMPRADOR@x.cl")
        self.webpay.create.assert_not_called()
        self.pagar((self.general, 1))
        self.pagar((self.general, 4), email="otra@x.cl")
        self.assertEqual(self.webpay.create.call_count, 2)


class ConservacionTests(ComprasTestCase):
    def test_el_enlace_vence_un_mes_despues(self):
        orden = self.orden_pagada((self.general, 1))
        for dias, estados in [(29, (200, 200)), (31, (200, 404))]:
            self.evento.fecha_termino = timezone.localdate() - timedelta(days=dias)
            self.evento.save()
            pagina = self.client.get(reverse("orders:public-checkout-success", args=[orden.codigo]))
            pdf = self.client.get(reverse("orders:public-order-pdf", args=[orden.codigo]))
            self.assertEqual((pagina.status_code, pdf.status_code), estados)
            self.assertEqual("comprador@x.cl" in pagina.content.decode(), dias == 29)
            self.assertIn("no-store", pagina["Cache-Control"])

    def test_limpiar_datos(self):
        orden = self.orden_pagada((self.general, 1))
        for dias, simular, queda in [(300, False, True), (400, True, True), (400, False, False)]:
            self.evento.fecha_termino = timezone.localdate() - timedelta(days=dias)
            self.evento.save()
            call_command("limpiar_datos", simular=simular, stdout=io.StringIO())
            orden.refresh_from_db()
            self.assertEqual(orden.comprador_email == "comprador@x.cl", queda)
        self.assertEqual((orden.total, orden.tickets.get().asistente_email), (15000, ""))
