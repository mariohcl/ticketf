import base64
import re
import time
from unittest import mock

from django.core import mail
from django.core.management import call_command
from django.test import Client, RequestFactory, SimpleTestCase, override_settings
from django.urls import URLPattern, URLResolver, get_resolver, reverse

from accounts import dos_pasos as dp
from accounts.models import DosPasos, RegistroAuditoria, User, UsuarioRol
from core.pruebas import CLAVE, BaseTestCase
from core.red import ip_cliente
from orders.models import Orden

# Todo lo que se puede abrir sin iniciar sesión. Una ruta nueva que no esté aquí
# y no exija sesión hace fallar la prueba.
PUBLICAS = {
    "public:home", "public:privacy_policy", "public:cookie_policy", "public:terms_of_use",
    "public:data_protection_law",
    "accounts:login", "accounts:logout", "logout", "accounts:register", "accounts:register_normal",
    "accounts:password_reset", "accounts:password_reset_done", "accounts:password_reset_confirm",
    "accounts:password_reset_complete",
    "orders:public-home", "orders:public-event", "orders:public-checkout-step1", "orders:public-checkout-step3",
    "orders:public-checkout-pay", "orders:public-checkout-create", "orders:public-checkout-success",
    "orders:public-order-pdf", "orders:webpay-return", "orders:public-checkout-reservar",
    "orders:public-checkout-cancelar", "orders:public-ticket", "orders:ticket-nombre", "orders:ticket-traspasar",
    "orders:public-recuperar", "orders:api-promo-validar", "orders:shared_code_validate",
    "orders:ticket_qr",  # hay que conocer el código secreto del ticket
}
STAFF = {"orders:validator", "orders:validate", "orders:validate-manual", "orders:contador", "orders:buscar-asistente", "accounts:select_account", "accounts:admin_dashboard"}
DEL_USUARIO = {
    "accounts:profile", "accounts:profile_api", "accounts:user_ticket_detail", "orders:ticket_pdf_user",
    "accounts:verificar_correo", "accounts:reenviar_verificacion", "accounts:dos_pasos",
    "accounts:dos_pasos_activar", "accounts:dos_pasos_desactivar", "accounts:mis_datos",
    "accounts:eliminar_mi_cuenta",
}
VALORES = {
    "uuid": "00000000-0000-4000-8000-000000000000", "int": 1, "slug": "feria", "str": "x",
}


def rutas(patrones, prefijo=""):
    for p in patrones:
        if isinstance(p, URLResolver):
            if p.app_name == "admin":
                continue
            yield from rutas(p.url_patterns, f"{prefijo}{p.namespace}:" if p.namespace else prefijo)
        elif isinstance(p, URLPattern) and p.name:
            yield prefijo + p.name, {
                k: VALORES[type(c).__name__.replace("Converter", "").lower().replace("string", "str")]
                for k, c in p.pattern.converters.items()
            }


class TodasLasRutasTests(BaseTestCase):
    def recorrer(self, excepto):
        nombres = {}
        for nombre, valores in rutas(get_resolver().url_patterns):
            if nombre not in excepto:
                nombres[nombre] = reverse(nombre, kwargs=valores)
        self.assertGreater(len(nombres), 20)
        return nombres.items()

    def bloqueada(self, r, destinos):
        return r.status_code == 403 or (r.status_code == 302 and r["Location"].startswith(destinos))

    def test_nada_privado_se_abre_sin_sesion(self):
        for nombre, url in self.recorrer(PUBLICAS):
            for metodo in ("get", "post"):
                r = getattr(self.client, metodo)(url)
                with self.subTest(ruta=nombre, metodo=metodo):
                    self.assertTrue(r.status_code == 405 or self.bloqueada(r, reverse("accounts:login")), r)

    def test_el_staff_y_los_compradores_solo_ven_lo_suyo(self):
        inicio, elegir = reverse("public:home"), reverse("accounts:select_account")
        for user, propias in [(self.staff, STAFF), (self.sin_rol, {"accounts:select_account"})]:
            self.client.force_login(user)
            for nombre, url in self.recorrer(PUBLICAS | DEL_USUARIO | propias):
                for metodo in ("get", "post"):
                    r = getattr(self.client, metodo)(url)
                    with self.subTest(user=user, ruta=nombre, metodo=metodo):
                        self.assertTrue(
                            r.status_code == 405 or self.bloqueada(r, (elegir, reverse("accounts:login")))
                            or (r.status_code == 302 and r["Location"] == inicio), r,
                        )

    def test_el_panel_del_staff_es_el_validador(self):
        self.client.force_login(self.staff)
        self.assertRedirects(self.client.get(reverse("accounts:admin_dashboard")), reverse("orders:validator"))
        self.assertNotContains(self.client.get(reverse("orders:validator")), f'href="{reverse("orders:list")}"')


class TotpTests(SimpleTestCase):
    def test_vectores_del_estandar(self):
        # RFC 6238, apéndice B (últimos 6 dígitos)
        secreto = base64.b32encode(b"1234567890" * 2).decode()  # el que publica el estándar
        for segundos, codigo in [(59, "287082"), (1111111109, "081804"), (2000000000, "279037")]:
            self.assertEqual(dp.codigo_en(secreto, segundos // 30), codigo)


@override_settings(DOS_PASOS_OBLIGATORIO=True)
class DosPasosTests(BaseTestCase):
    def setUp(self):
        super().setUp()
        # Reloj fijo: el código cambia cada 30 segundos y podría hacerlo a mitad de una prueba
        reloj = mock.patch("accounts.dos_pasos.time.time", return_value=time.time())
        reloj.start()
        self.addCleanup(reloj.stop)

    def codigo(self, user, mas=0):
        return dp.codigo_en(user.dos_pasos.secreto, int(time.time()) // 30 + mas)

    def entrar(self, user=None):
        self.client.logout()
        return self.client.post(reverse("accounts:login"), {"username": (user or self.admin).email, "password": CLAVE})

    def activar(self):
        self.entrar()
        self.client.get(reverse("accounts:dos_pasos_activar"))
        r = self.client.post(reverse("accounts:dos_pasos_activar"), {"codigo": self.codigo(self.admin)})
        return r.context["codigos"]

    def panel(self):
        return self.client.get(reverse("accounts:admin_dashboard"))

    def test_los_admin_tienen_que_activarla(self):
        for user in (self.admin, self.superusuario):
            self.entrar(user)
            for url in (reverse("accounts:admin_dashboard"), reverse("orders:list"), "/admin/"):
                self.assertIn(reverse("accounts:dos_pasos_activar"), self.client.get(url)["Location"])
        for user in (self.staff, self.sin_rol):
            self.entrar(user)
            self.assertEqual(self.client.get(reverse("accounts:profile")).status_code, 200)

    def test_con_solo_la_clave_no_se_entra(self):
        self.activar()
        self.assertEqual(self.panel().status_code, 200)
        self.entrar()
        self.assertIn(reverse("accounts:dos_pasos"), self.panel()["Location"])
        self.client.post(reverse("accounts:dos_pasos"), {"codigo": "000000"})
        self.assertEqual(self.panel().status_code, 302)
        # El código que se usó para activar no sirve otra vez; el siguiente sí
        self.client.post(reverse("accounts:dos_pasos"), {"codigo": self.codigo(self.admin)})
        self.assertEqual(self.panel().status_code, 302)
        self.client.post(reverse("accounts:dos_pasos"), {"codigo": self.codigo(self.admin, 1)})
        self.assertEqual(self.panel().status_code, 200)

    def test_un_codigo_de_respaldo_sirve_una_vez(self):
        codigo = self.activar()[0]
        for esperado in (200, 302):
            self.entrar()
            self.client.post(reverse("accounts:dos_pasos"), {"codigo": codigo})
            self.assertEqual(self.panel().status_code, esperado)

    def test_limite_de_intentos(self):
        self.activar()
        self.entrar()
        for _ in range(5):
            self.client.post(reverse("accounts:dos_pasos"), {"codigo": "000000"})
        r = self.client.post(reverse("accounts:dos_pasos"), {"codigo": self.codigo(self.admin, 1)})
        self.assertEqual(r.status_code, 429)

    def test_un_admin_no_la_puede_quitar_pero_el_servidor_si(self):
        self.activar()
        self.client.post(reverse("accounts:dos_pasos_desactivar"), {"password": CLAVE})
        self.assertTrue(DosPasos.objects.filter(usuario=self.admin).exists())
        with mock.patch("sys.stdout"):
            call_command("quitar_dos_pasos", self.admin.email)
        self.assertFalse(DosPasos.objects.filter(usuario=self.admin).exists())

    def test_no_redirige_a_otro_sitio(self):
        self.activar()
        self.entrar()
        r = self.client.post(
            reverse("accounts:dos_pasos"), {"codigo": self.codigo(self.admin, 1), "next": "https://malo.cl/"}
        )
        self.assertEqual(r["Location"], "/")


class LimitesTests(BaseTestCase):
    def entrar(self, email, clave, ip="1.1.1.1"):
        return self.client.post(
            reverse("accounts:login"), {"username": email, "password": clave}, REMOTE_ADDR=ip
        )

    def test_inicio_de_sesion(self):
        for _ in range(5):
            self.assertEqual(self.entrar("admin@a.cl", "mala").status_code, 200)
        self.assertEqual(self.entrar("ADMIN@a.cl", CLAVE).status_code, 429)
        # Quien ataca no bloquea al dueño, que entra desde otro lugar
        self.assertEqual(self.entrar("admin@a.cl", CLAVE, "2.2.2.2").status_code, 302)

    def test_el_admin_de_django_usa_el_mismo_ingreso(self):
        self.assertIn(reverse("accounts:login"), self.client.get("/admin/login/?next=/admin/")["Location"])

    def test_codigos_de_descuento(self):
        url = reverse("orders:api-promo-validar")
        estados = [self.client.post(url, {}, content_type="application/json").status_code for _ in range(21)]
        self.assertEqual((estados[19], estados[20]), (400, 429))

    def test_recuperar_clave(self):
        estados = [self.client.post(reverse("accounts:password_reset"), {"email": "a@a.cl"}).status_code for _ in range(6)]
        self.assertEqual(estados, [302] * 5 + [429])

    def test_la_ip_no_se_puede_falsear(self):
        peticion = RequestFactory().get("/", HTTP_X_FORWARDED_FOR="9.9.9.9, 3.3.3.3", REMOTE_ADDR="10.0.0.1")
        self.assertEqual(ip_cliente(peticion), "10.0.0.1")
        with override_settings(SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https")):
            self.assertEqual(ip_cliente(peticion), "3.3.3.3")


class SesionesTests(BaseTestCase):
    def test_cambiar_la_clave_cierra_las_demas_sesiones(self):
        aqui, otro = Client(), Client()
        for c in (aqui, otro):
            c.force_login(self.sin_rol)
        datos = {
            "nombres": "A", "apellido1": "B", "telefono_movil": "912345678", "pais": "CL",
            "new_password1": "Clave-nueva-larga-1", "new_password2": "Clave-nueva-larga-1",
        }
        perfil = reverse("accounts:profile")
        aqui.post(perfil, datos)
        self.assertTrue(User.objects.get(pk=self.sin_rol.pk).check_password(CLAVE))  # faltó la actual
        aqui.post(perfil, {**datos, "current_password": CLAVE})
        self.assertEqual((aqui.get(perfil).status_code, otro.get(perfil).status_code), (200, 302))


class EquipoTests(BaseTestCase):
    def setUp(self):
        self.client.force_login(self.admin)

    def test_agregar_a_alguien_nuevo(self):
        self.client.post(reverse("accounts:equipo"), {"nombre": "Pía", "email": "Pia@x.cl"})
        rol = UsuarioRol.objects.get(usuario__email="pia@x.cl")
        self.assertEqual((rol.rol, rol.cuenta), ("staff", self.cuenta))
        # Crea su propia clave con el enlace del correo
        c = Client()
        enlace = re.search(r"http://testserver(\S+)", mail.outbox[0].body).group(1)
        r = c.get(enlace, follow=True)
        c.post(r.request["PATH_INFO"], {"new_password1": CLAVE, "new_password2": CLAVE})
        self.assertTrue(c.login(username="pia@x.cl", password=CLAVE))
        self.assertEqual(c.get(reverse("orders:validator")).status_code, 200)

    def test_no_rebaja_a_otro_admin_ni_toca_otra_cuenta(self):
        self.client.post(reverse("accounts:equipo"), {"nombre": "x", "email": self.admin.email})
        self.assertTrue(UsuarioRol.objects.filter(usuario=self.admin, rol="admin").exists())
        ajeno = UsuarioRol.objects.get(usuario=self.admin_b)
        self.assertEqual(self.client.post(reverse("accounts:equipo_quitar", args=[ajeno.id])).status_code, 404)

    def test_quitar_corta_el_acceso(self):
        c = Client()
        c.force_login(self.staff)
        self.client.post(reverse("accounts:equipo_quitar", args=[UsuarioRol.objects.get(usuario=self.staff).id]))
        self.assertEqual(c.get(reverse("orders:validator")).status_code, 302)


class AuditoriaTests(BaseTestCase):
    def test_registra_y_cada_cuenta_ve_lo_suyo(self):
        self.client.force_login(self.admin)
        self.client.post(
            reverse("tickets:edit", args=[self.evento.id, self.general.id]),
            {
                "nombre": "General", "precio": "18000", "access_policy": "un_dia", "reentry_rule": "ilimitado",
                "activo": "on", "min_por_orden": 1, "maximo_por_orden": 10,
                "etapas-TOTAL_FORMS": 0, "etapas-INITIAL_FORMS": 0,
            },
        )
        r = RegistroAuditoria.objects.get(accion="Cambió un precio")
        self.assertEqual((r.usuario, r.cuenta, r.ip), (self.admin, self.cuenta, "127.0.0.1"))
        self.assertIn("de $15.000 a $18.000", r.detalle)
        b"".join(self.client.get(reverse("orders:event-export-csv", args=[self.evento.id])).streaming_content)
        self.assertContains(self.client.get(reverse("accounts:auditoria") + "?todas=1"), "Exportó los asistentes")
        self.client.force_login(self.admin_b)
        self.assertNotContains(self.client.get(reverse("accounts:auditoria") + "?todas=1"), "Cambió un precio")


class DatosPersonalesTests(BaseTestCase):
    def test_eliminar_la_cuenta(self):
        import datetime
        self.sin_rol.email_verificado = True
        self.sin_rol.save()
        self.evento.fecha_inicio = datetime.date(2020, 1, 1)
        self.evento.save()
        orden = Orden.objects.create(
            cuenta=self.cuenta, evento=self.evento, comprador_email="persona@x.cl", estado="pagada", total=5000
        )
        self.client.force_login(self.sin_rol)
        self.assertEqual(self.client.get(reverse("accounts:mis_datos")).json()["compras"][0]["orden"], orden.id)
        self.client.post(reverse("accounts:eliminar_mi_cuenta"), {"password": "mala"})
        self.assertTrue(User.objects.filter(pk=self.sin_rol.pk).exists())
        self.client.post(reverse("accounts:eliminar_mi_cuenta"), {"password": CLAVE})
        self.assertFalse(User.objects.filter(pk=self.sin_rol.pk).exists())
        orden.refresh_from_db()
        self.assertEqual((orden.comprador_email, orden.total), (f"orden-{orden.id}@anonimo.invalid", 5000))

    def test_el_equipo_no_se_elimina_solo(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("accounts:eliminar_mi_cuenta"), {"password": CLAVE})
        self.assertTrue(User.objects.filter(pk=self.admin.pk).exists())


class CabecerasTests(BaseTestCase):
    def test_csp_y_nonce(self):
        r = self.client.get(reverse("accounts:register_normal"))
        csp = r["Content-Security-Policy"]
        nonce = re.search(r"'nonce-([^']+)'", csp).group(1)
        self.assertContains(r, f'<script nonce="{nonce}">')
        self.assertNotIn("unsafe-inline", csp.split("style-src")[0])

    def test_las_plantillas_no_tienen_scripts_sueltos(self):
        from django.conf import settings
        for p in (settings.BASE_DIR / "templates").rglob("*.html"):
            html = p.read_text(encoding="utf-8")
            with self.subTest(plantilla=p.name):
                self.assertNotRegex(html, r"<script>|<[^>]+\son(click|submit|change|load)=|<script[^>]+https?://")
