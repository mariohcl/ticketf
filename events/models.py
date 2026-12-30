import uuid

from django.core.validators import MinValueValidator
from django.db import models
from accounts.models import Cuenta
from django.utils.text import slugify

ESTADOS = [("borrador","Borrador"),("activo","Activo"),("inactivo","Inactivo"),("cancelado","Cancelado")]

def ruta_banner(instance, filename):
    """El nombre lo pone el sitio: el original puede traer cualquier cosa."""
    extension = filename.rsplit(".", 1)[-1].lower()
    return f"event_banners/{uuid.uuid4().hex}.{extension}"


class EventoQuerySet(models.QuerySet):
    def a_la_venta(self):
        """Los que el público puede ver y comprar: evento activo de una cuenta activa."""
        return self.filter(estado="activo", cuenta__estado="activa")


class Evento(models.Model):
    id = models.BigAutoField(primary_key=True)
    cuenta = models.ForeignKey(Cuenta, on_delete=models.CASCADE, related_name="eventos")
    nombre = models.CharField(max_length=160)
    slug = models.SlugField(max_length=170, unique=True)
    estado = models.CharField(max_length=15, choices=ESTADOS, default="borrador")
    fecha_inicio = models.DateField(null=True, blank=True)
    fecha_termino = models.DateField(null=True, blank=True)
    ubicacion = models.CharField(max_length=200, blank=True)
    banner = models.ImageField(upload_to=ruta_banner, blank=True, null=True)
    descripcion = models.TextField(blank=True)  
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)
    cupo = models.PositiveIntegerField(
        "Cupo total", null=True, blank=True, validators=[MinValueValidator(1)],
        help_text="Entradas que se pueden vender entre todos los tipos. No cuenta estacionamientos. Vacío: sin límite.",
    )
    cupo_cortesias = models.PositiveIntegerField(
        "Cupo de cortesías", null=True, blank=True,
        help_text="Cuántas entradas se pueden regalar desde el panel. Vacío: sin límite.",
    )
    permite_traspaso = models.BooleanField("Permitir traspasar entradas", default=True)
    max_por_persona = models.PositiveSmallIntegerField(
        "Máximo de entradas por persona", default=10, validators=[MinValueValidator(1)],
        help_text="Suma todas las compras hechas con un mismo correo. No cuenta estacionamientos.",
    )
    codigo_compartido = models.BooleanField(
        "Regalar código para compartir",
        default=False,
        help_text="Quien compra N entradas recibe un código para N-1 entradas gratis.",
    )

    objects = EventoQuerySet.as_manager()

    class Meta:
        ordering = ("-creado_en",)

    def _slug_libre(self):
        """El slug va en la dirección pública, así que no se puede repetir en el sitio."""
        base = slugify(self.nombre)[:160] or "evento"
        slug, n = base, 2
        while Evento.objects.filter(slug=slug).exclude(pk=self.pk).exists():
            slug, n = f"{base}-{n}", n + 1
        return slug

    def tiene_ventas(self) -> bool:
        return self.ordenes.exists()

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = self._slug_libre()
        super().save(*args, **kwargs)

    def __str__(self): return f"{self.nombre} ({self.cuenta.nombre})"
