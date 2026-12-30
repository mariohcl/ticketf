"""Datos comunes para las pruebas automáticas."""
from django.test import TestCase

from accounts.models import Cuenta, User, UsuarioRol
from events.models import Evento
from tickets.models import TipoTicket

CLAVE = "Clave-de-prueba-99"


class BaseTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.cuenta = Cuenta.objects.create(nombre="Productora A")
        cls.otra_cuenta = Cuenta.objects.create(nombre="Productora B")
        cls.admin = cls.crear_usuario("admin@a.cl", cls.cuenta, "admin")
        cls.staff = cls.crear_usuario("staff@a.cl", cls.cuenta, "staff")
        cls.admin_b = cls.crear_usuario("admin@b.cl", cls.otra_cuenta, "admin")
        cls.sin_rol = cls.crear_usuario("persona@x.cl")
        cls.superusuario = User.objects.create_superuser("super@x.cl", CLAVE)

        cls.evento = Evento.objects.create(cuenta=cls.cuenta, nombre="Feria", estado="activo")
        cls.general = TipoTicket.objects.create(evento=cls.evento, nombre="General", precio=15000)
        cls.vip = TipoTicket.objects.create(evento=cls.evento, nombre="VIP", precio=50000, is_vip=True)
        cls.gratis = TipoTicket.objects.create(evento=cls.evento, nombre="Gratis", is_free=True)

    @staticmethod
    def crear_usuario(email, cuenta=None, rol="admin", **extra):
        user = User.objects.create_user(email, CLAVE, **extra)
        if cuenta:
            UsuarioRol.objects.create(usuario=user, cuenta=cuenta, rol=rol)
        return user
