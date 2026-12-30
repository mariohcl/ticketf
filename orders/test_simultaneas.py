"""Pruebas con hilos de verdad: cada uno abre su propia conexión a la base."""
import threading

from django.db import connection
from django.test import TransactionTestCase

from core.pruebas import BaseTestCase
from orders.models import Orden, Ticket
from orders.services.acceso import registrar_ingreso
from orders.services.checkout import CompraError, crear_orden_pendiente, finalizar_pago_y_generar_codigo


class SimultaneasTests(TransactionTestCase):
    HILOS = 8

    def setUp(self):
        # En memoria, SQLite no comparte la base entre hilos
        if connection.vendor == "sqlite" and connection.is_in_memory_db():
            self.skipTest("Se prueba en PostgreSQL")
        BaseTestCase.setUpTestData.__func__(self)
        self.general.cupo = 1
        self.general.save()

    crear_usuario = staticmethod(BaseTestCase.crear_usuario)

    def a_la_vez(self, funcion):
        barrera, resultados = threading.Barrier(self.HILOS), []

        def correr():
            try:
                barrera.wait()
                resultados.append(funcion())
            except Exception as e:
                resultados.append(type(e))
            finally:
                connection.close()

        hilos = [threading.Thread(target=correr) for _ in range(self.HILOS)]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join()
        return resultados

    def reservar(self):
        crear_orden_pendiente(
            evento=self.evento, items=[{"tipo_ticket_id": self.general.id, "cantidad": 1}], comprador_email="a@x.cl"
        )
        return "ok"

    def test_la_ultima_entrada_es_de_una_sola_persona(self):
        r = self.a_la_vez(self.reservar)
        self.assertEqual((r.count("ok"), r.count(CompraError)), (1, self.HILOS - 1))
        self.assertEqual(Orden.objects.count(), 1)

    def test_confirmar_y_entrar_una_sola_vez(self):
        self.reservar()
        r = self.a_la_vez(lambda: finalizar_pago_y_generar_codigo(Orden.objects.get(), medio_pago="webpay"))
        self.assertEqual((r.count(True), Ticket.objects.count()), (1, 1))
        r = self.a_la_vez(
            lambda: registrar_ingreso(Ticket.objects.select_related("tipo", "evento", "orden").get())
        )
        self.assertEqual((r.count(None), r.count("ALREADY_USED")), (1, self.HILOS - 1))
