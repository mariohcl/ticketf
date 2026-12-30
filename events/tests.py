import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from PIL import Image

from core.pruebas import BaseTestCase
from events.models import Evento, ruta_banner
from events.views import EventoForm
from orders.models import Orden
from orders.services.checkout import crear_orden_pendiente


class SlugTests(BaseTestCase):
    def test_dos_productoras_con_el_mismo_nombre(self):
        otro = Evento.objects.create(cuenta=self.otra_cuenta, nombre="Feria", estado="activo")
        self.assertEqual((self.evento.slug, otro.slug), ("feria", "feria-2"))
        for e in (self.evento, otro):
            r = self.client.get(reverse("orders:public-event", args=[e.slug]))
            self.assertEqual(r.context["event"], e)

    def test_un_nombre_sin_letras_igual_tiene_direccion(self):
        self.assertEqual(Evento.objects.create(cuenta=self.cuenta, nombre="!!!").slug, "evento")


class EliminarTests(BaseTestCase):
    def setUp(self):
        self.client.force_login(self.admin)
        self.del_evento = reverse("events:delete", args=[self.evento.id])
        self.del_tipo = reverse("tickets:delete", args=[self.evento.id, self.general.id])

    def test_con_ventas_no_se_elimina_y_ofrece_desactivar(self):
        crear_orden_pendiente(
            evento=self.evento, comprador_email="a@x.cl",
            items=[{"tipo_ticket_id": self.general.id, "cantidad": 1}],
        )
        for url in (self.del_evento, self.del_tipo):
            self.assertContains(self.client.post(url, follow=True), "no se puede eliminar")
            self.assertContains(self.client.get(url), "Desactivar")
            self.assertEqual(self.client.post(url, {"accion": "desactivar"}).status_code, 302)
        self.evento.refresh_from_db()
        self.general.refresh_from_db()
        self.assertEqual((self.evento.estado, self.general.activo, Orden.objects.count()), ("inactivo", False, 1))

    def test_sin_ventas_se_elimina(self):
        self.client.post(self.del_tipo)
        self.client.post(self.del_evento)
        self.assertFalse(Evento.objects.filter(pk=self.evento.pk).exists())


class ImagenTests(BaseTestCase):
    def subir(self, contenido, nombre):
        return EventoForm(
            {"nombre": "x", "estado": "activo", "max_por_persona": 5}, {"banner": SimpleUploadedFile(nombre, contenido)}
        )

    def imagen(self, formato, lado=10):
        buf = io.BytesIO()
        Image.new("RGB", (lado, lado)).save(buf, formato)
        return buf.getvalue()

    def test_solo_imagenes_de_verdad(self):
        for contenido, nombre in [
            (b"<script>alert(1)</script>", "a.png"), (b"<svg xmlns='http://www.w3.org/2000/svg'/>", "a.svg"),
            (self.imagen("GIF"), "a.gif"), (self.imagen("PNG", 6001), "a.png"),
        ]:
            with self.subTest(nombre=nombre):
                self.assertIn("banner", self.subir(contenido, nombre).errors)

    def test_el_nombre_lo_pone_el_sitio(self):
        form = self.subir(self.imagen("PNG"), "mi foto.jpg")
        self.assertTrue(form.is_valid(), form.errors)
        ruta = ruta_banner(None, form.cleaned_data["banner"].name)
        self.assertRegex(ruta, r"^event_banners/[0-9a-f]{32}\.png$")
