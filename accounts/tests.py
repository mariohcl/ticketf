import re

from django.core import mail
from django.test import Client
from django.urls import reverse

from accounts.models import Cuenta, User, UsuarioRol
from core.pruebas import CLAVE, BaseTestCase
from orders.models import Orden
from orders.services.checkout import finalizar_pago_y_generar_codigo

REGISTRO = {"nombres": "Ana Rojas", "acepta_terminos": "on"}


class CuentasTests(BaseTestCase):
    def elegir(self, user, cuenta):
        self.client.force_login(user)
        return self.client.post(reverse("accounts:select_account"), {"cuenta_id": str(cuenta.id)})

    def panel(self):
        return self.client.get(reverse("accounts:admin_dashboard"))

    def test_no_se_puede_elegir_una_cuenta_ajena(self):
        for user in [self.sin_rol, self.admin_b]:
            self.assertContains(self.elegir(user, self.cuenta), "No tienes acceso")
            self.assertNotIn("cuenta_id", self.client.session)
        self.client.post(reverse("accounts:select_account"), {"cuenta_id": "x"})

    def test_perder_el_rol_corta_el_acceso(self):
        self.elegir(self.admin, self.cuenta)
        self.assertEqual(self.panel().status_code, 200)
        UsuarioRol.objects.filter(usuario=self.admin).update(activo=False)
        self.assertEqual(self.panel().status_code, 302)

    def test_suspender_corta_el_acceso_y_reactivar_lo_devuelve(self):
        dueno = Client()
        dueno.force_login(self.admin)
        self.client.force_login(self.superusuario)
        for vista, codigo in [("super_eliminar_cuenta", 302), ("super_reactivar_cuenta", 200)]:
            self.client.post(reverse(f"accounts:{vista}", args=[self.cuenta.id]))
            self.assertEqual(dueno.get(reverse("accounts:admin_dashboard")).status_code, codigo)

    def test_el_superusuario_entra_a_todo(self):
        self.elegir(self.superusuario, self.cuenta)
        for vista in ["accounts:admin_dashboard", "orders:list", "events:list", "tickets:discounts_list", "orders:validator"]:
            self.assertEqual(self.client.get(reverse(vista)).status_code, 200)

    def test_con_dos_cuentas_todo_muestra_la_elegida(self):
        UsuarioRol.objects.create(usuario=self.admin, cuenta=self.otra_cuenta, rol="admin")
        for cuenta in [self.cuenta, self.otra_cuenta]:
            self.elegir(self.admin, cuenta)
            for r in [self.panel(), self.client.get(reverse("accounts:account_plan"))]:
                self.assertEqual((r.context["cuenta"], r.context["cuenta_activa"]), (cuenta, cuenta))

    def test_sin_sesion_va_al_login(self):
        r = self.panel()
        self.assertTrue(r["Location"].startswith(reverse("accounts:login")))


class PlanTests(BaseTestCase):
    def test_solo_el_superusuario_cambia_el_plan(self):
        pagar, plan = reverse("accounts:account_plan_checkout"), reverse("accounts:account_plan")
        self.client.force_login(self.admin)
        self.client.post(pagar)
        self.assertEqual(self.client.post(plan, {"action": "upgrade"}).status_code, 403)
        self.cuenta.refresh_from_db()
        self.assertEqual(self.cuenta.plan, "basico")

        self.client.force_login(self.superusuario)
        self.client.post(reverse("accounts:select_account"), {"cuenta_id": str(self.cuenta.id)})
        self.client.post(pagar)
        self.cuenta.refresh_from_db()
        self.assertEqual(self.cuenta.plan, "premium")


class AsignarAdminTests(BaseTestCase):
    def asignar(self, **datos):
        self.client.force_login(self.superusuario)
        return self.client.post(reverse("accounts:super_asignar_admin", args=[self.cuenta.id]), datos)

    def test_a_un_usuario_existente_solo_le_agrega_el_rol(self):
        self.asignar(nombre="Otro", email="PERSONA@x.cl", password="Nueva-clave-88", confirm_password="Nueva-clave-88")
        u = User.objects.get(pk=self.sin_rol.pk)
        self.assertTrue(u.check_password(CLAVE))
        self.assertEqual((u.is_staff, u.first_name), (False, ""))
        self.assertTrue(UsuarioRol.objects.filter(usuario=u, cuenta=self.cuenta, rol="admin").exists())

    def test_un_usuario_nuevo_necesita_una_clave_segura(self):
        for clave in ["", "1"]:
            self.assertEqual(self.asignar(nombre="N", email="n@x.cl", password=clave, confirm_password=clave).status_code, 200)
        self.assertFalse(User.objects.filter(email="n@x.cl").exists())
        self.asignar(nombre="N", email="n@x.cl", password=CLAVE, confirm_password=CLAVE)
        self.assertTrue(User.objects.filter(email="n@x.cl").exists())


class RegistroTests(BaseTestCase):
    def setUp(self):
        orden = Orden.objects.create(cuenta=self.cuenta, evento=self.evento, comprador_email="ana@x.cl")
        orden.items.create(tipo=self.general, cantidad=1, precio_unitario=15000)
        finalizar_pago_y_generar_codigo(orden, medio_pago="webpay")
        self.ticket = orden.tickets.get()

    def registrar(self, clave=CLAVE):
        return self.client.post(reverse("accounts:register_normal"), {
            **REGISTRO, "email": "ana@x.cl", "password": clave,
        })

    def ve_sus_tickets(self):
        visibles = len(self.client.get(reverse("accounts:profile") + "?tab=tickets").context["tickets"])
        estados = {
            self.client.get(reverse("accounts:user_ticket_detail", args=[self.ticket.id])).status_code,
            self.client.get(reverse("orders:ticket_pdf_user", args=[self.ticket.code])).status_code,
        }
        self.assertEqual(estados, {200} if visibles else {404})
        return bool(visibles)

    def enlace(self):
        return re.search(r"http://testserver(\S+)", mail.outbox[-1].body).group(1)

    def test_claves_debiles(self):
        for clave in ["1", "12345678", "password"]:
            self.assertEqual(self.registrar(clave).status_code, 200)
        self.assertFalse(User.objects.filter(email="ana@x.cl").exists())

    def test_basta_nombre_correo_y_clave(self):
        self.assertEqual(self.registrar().status_code, 302)
        user = User.objects.get(email="ana@x.cl")
        self.assertEqual((user.first_name, user.profile.nombres), ("Ana Rojas", "Ana Rojas"))
        # Y puede guardar su perfil sin completar lo que nadie le pidió
        r = self.client.post(reverse("accounts:profile"), {"nombres": "Ana R.", "pais": "CL"})
        self.assertEqual(r.status_code, 302)
        user.profile.refresh_from_db()
        self.assertEqual(user.profile.nombres, "Ana R.")

    def test_un_solo_registro(self):
        self.assertRedirects(self.client.get(reverse("accounts:register")), reverse("accounts:register_normal"))
        self.client.post(reverse("accounts:register"), {"email": "z@x.cl", "password": "1"})
        self.assertFalse(User.objects.filter(email="z@x.cl").exists())

    def test_sin_confirmar_el_correo_no_ve_compras(self):
        self.assertEqual(self.registrar().status_code, 302)
        self.assertFalse(self.ve_sus_tickets())
        # Abrir el enlace no basta: hay que confirmar
        self.client.get(self.enlace())
        self.assertFalse(self.ve_sus_tickets())
        self.client.post(self.enlace())
        self.assertTrue(self.ve_sus_tickets())

    def test_el_enlace_no_sirve_en_otra_cuenta_ni_alterado(self):
        self.registrar()
        enlace = self.enlace()
        self.client.force_login(self.sin_rol)
        self.client.post(enlace)
        self.client.post(reverse("accounts:verificar_correo", args=["inventado"]))
        self.assertFalse(User.objects.filter(email_verificado=True).exists())

    def test_recuperar_la_clave_confirma_el_correo(self):
        self.registrar()
        self.client.logout()
        self.client.post(reverse("accounts:password_reset"), {"email": "ana@x.cl"})
        r = self.client.get(self.enlace(), follow=True)
        nueva = "Otra-clave-larga-77"
        self.client.post(r.request["PATH_INFO"], {"new_password1": nueva, "new_password2": nueva})
        self.assertTrue(self.client.login(username="ana@x.cl", password=nueva))
        self.assertTrue(self.ve_sus_tickets())
