import uuid
from datetime import timedelta
from django.db import models
from accounts.models import Cuenta
from events.models import Evento
from tickets.models import TipoTicket
from django.conf import settings
from django.utils import timezone


ESTADO_TICKET = [("disponible","Disponible"), ("quemado","Quemado"), ("anulado", "Anulado")]

ESTADO_ORDEN = [
    ("pendiente", "Pendiente"),
    ("pagada", "Pagada"),
    ("rechazada", "Rechazada"),
    ("vencida", "Vencida"),
    ("anulada", "Anulada"),
    ("devuelta", "Devuelta"),
]

MEDIO_PAGO = [
    ("webpay", "Webpay"),
    ("gratis", "Gratis"),
    ("manual", "Creada en el panel"),
    ("cortesia", "Cortesía"),
]

CORREO = [("no", "No se envió"), ("pendiente", "Pendiente"), ("enviado", "Enviado"), ("error", "Falló")]


class Orden(models.Model):
    # Va en los enlaces públicos: el número de orden se puede adivinar, este no
    codigo = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    cuenta = models.ForeignKey(Cuenta, on_delete=models.CASCADE, related_name="ordenes")
    evento = models.ForeignKey(Evento, on_delete=models.PROTECT, related_name="ordenes")
    comprador_email = models.EmailField(blank=True)
    comprador_nombre = models.CharField(max_length=150, blank=True)
    patente = models.CharField(max_length=10, blank=True)
    estado = models.CharField(max_length=12, choices=ESTADO_ORDEN, default="pendiente")
    created_at = models.DateTimeField(auto_now_add=True)

    # Montos en pesos enteros, calculados en el servidor al crear la orden
    subtotal = models.PositiveIntegerField(default=0)
    descuento = models.PositiveIntegerField(default=0)
    total = models.PositiveIntegerField(default=0)

    # Código aplicado. usos_codigo: cuántos usos le descuenta esta orden
    codigo_descuento = models.CharField(max_length=50, blank=True)
    discount_code = models.ForeignKey(
        "tickets.DiscountCode", null=True, blank=True, on_delete=models.SET_NULL, related_name="ordenes"
    )
    shared_code = models.ForeignKey(
        "orders.SharedPurchaseCode", null=True, blank=True, on_delete=models.SET_NULL, related_name="ordenes_que_lo_usan"
    )
    usos_codigo = models.PositiveIntegerField(default=0)

    # Las entradas quedan apartadas hasta esta hora
    reserva_hasta = models.DateTimeField(null=True, blank=True, db_index=True)

    # Porcentaje vigente al vender: cambiarlo después no altera las liquidaciones
    comision_porcentaje = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    creada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    correo_estado = models.CharField(max_length=10, choices=CORREO, default="no")
    correo_intentos = models.PositiveSmallIntegerField(default=0)

    # Pago. De la tarjeta solo se guardan los últimos 4 dígitos
    medio_pago = models.CharField(max_length=10, choices=MEDIO_PAGO, blank=True)
    pagada_en = models.DateTimeField(null=True, blank=True)
    buy_order = models.CharField(max_length=26, unique=True, null=True, blank=True)
    webpay_token = models.CharField(max_length=64, unique=True, null=True, blank=True)
    authorization_code = models.CharField(max_length=10, blank=True)
    card_last4 = models.CharField(max_length=4, blank=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return f"Orden #{self.id} · {self.evento.nombre}"

    def enlace_vigente(self) -> bool:
        """El enlace secreto deja de abrir un mes después del evento."""
        fin = self.evento.fecha_termino or self.evento.fecha_inicio
        return not fin or timezone.localdate() <= fin + timedelta(days=30)


class OrdenItem(models.Model):
    """Lo que se pidió. Los tickets se emiten a partir de esto, cuando la orden se paga."""
    orden = models.ForeignKey(Orden, on_delete=models.CASCADE, related_name="items")
    tipo = models.ForeignKey(TipoTicket, on_delete=models.PROTECT, related_name="items_orden")
    cantidad = models.PositiveIntegerField()
    precio_unitario = models.PositiveIntegerField()
    etapa = models.ForeignKey("tickets.EtapaPrecio", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    @property
    def subtotal(self):
        return self.cantidad * self.precio_unitario

    def __str__(self):
        return f"{self.cantidad} × {self.tipo.nombre}"


class Ticket(models.Model):
    orden = models.ForeignKey(Orden, on_delete=models.CASCADE, related_name="tickets")
    evento = models.ForeignKey(Evento, on_delete=models.PROTECT, related_name="tickets")
    tipo = models.ForeignKey(TipoTicket, on_delete=models.PROTECT, related_name="tickets")
    #code = models.CharField(max_length=36, unique=True, db_index=True)  # UUID
    code = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    estado = models.CharField(max_length=20, choices=ESTADO_TICKET, default="disponible")
    used_at = models.DateTimeField(null=True, blank=True)  # primer ingreso
    ultimo_ingreso = models.DateTimeField(null=True, blank=True)
    ingresos = models.PositiveIntegerField(default=0)
    asistente_email = models.EmailField(blank=True)
    asistente_nombre = models.CharField(max_length=150, blank=True)
    # Si se traspasó, quien compró ya no puede ver el código
    traspasado = models.BooleanField(default=False)
    etapa = models.ForeignKey("tickets.EtapaPrecio", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # Precio al momento de la compra, antes de descuentos
    precio = models.PositiveIntegerField(default=0)
    replaced_by = models.OneToOneField("self",null=True,blank=True,on_delete=models.SET_NULL,related_name="replaces",
)

    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = str(uuid.uuid4())
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.tipo.nombre} · {self.code}"

    def es_de(self, user) -> bool:
        """Es suyo si lo compró o le llegó a su correo, y demostró que ese correo es suyo."""
        if not user.is_authenticated or not user.email_verificado:
            return False
        correos = {self.asistente_email.lower()}
        if not self.traspasado:
            correos.add(self.orden.comprador_email.lower())
        return user.email.lower() in correos


class Devolucion(models.Model):
    ESTADOS = [
        ("por_revisar", "Por revisar"),
        ("hecha", "Hecha"),
        ("fallida", "Rechazada por Webpay"),
    ]
    orden = models.ForeignKey(Orden, on_delete=models.PROTECT, related_name="devoluciones")
    tickets = models.ManyToManyField(Ticket, blank=True, related_name="devoluciones")
    monto = models.PositiveIntegerField()
    motivo = models.CharField(max_length=255)
    # Parte "por revisar": si se corta la conexión con Webpay, no se sabe si se devolvió
    estado = models.CharField(max_length=12, choices=ESTADOS, default="por_revisar")
    detalle = models.CharField(max_length=255, blank=True)
    creada_por = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    creada_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-creada_en", "-id")


class AvisoEvento(models.Model):
    """Mensaje a todos los que tienen entradas de un evento."""
    evento = models.ForeignKey(Evento, on_delete=models.CASCADE, related_name="avisos")
    asunto = models.CharField(max_length=150)
    mensaje = models.TextField()
    creado_por = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-creado_en",)

    def enviados(self):
        return self.envios.filter(estado="enviado").count()

    def pendientes(self):
        return self.envios.filter(estado="pendiente").count()

    def fallidos(self):
        return self.envios.filter(estado="error").count()


class AvisoEnvio(models.Model):
    aviso = models.ForeignKey(AvisoEvento, on_delete=models.CASCADE, related_name="envios")
    email = models.EmailField()
    estado = models.CharField(
        max_length=10, default="pendiente", db_index=True,
        choices=[("pendiente", "Pendiente"), ("enviado", "Enviado"), ("error", "Falló")],
    )
    intentos = models.PositiveSmallIntegerField(default=0)


class TicketActionLog(models.Model):
    ticket = models.ForeignKey("Ticket", related_name="action_logs", on_delete=models.CASCADE)
    action = models.CharField(max_length=30)  # "anular" | "reemitir" | "reenviar"
    reason = models.CharField(max_length=255, blank=True, default="")
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} · {self.action} · ticket #{self.ticket_id}"



class AccessPoint(models.Model):
    """Puerta / torniquete / zona de control."""
    cuenta = models.ForeignKey('accounts.Cuenta', on_delete=models.CASCADE, related_name='access_points')
    nombre = models.CharField(max_length=80)
    activo = models.BooleanField(default=True)

    class Meta:
        unique_together = ('cuenta', 'nombre')
        ordering = ('nombre',)

    def __str__(self):
        return f'{self.nombre} ({self.cuenta.nombre})'


class AccessRole(models.Model):
    """Permisos por puerta: qué usuario puede validar en qué access point."""
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    access_point = models.ForeignKey(AccessPoint, on_delete=models.CASCADE, related_name='roles')
    activo = models.BooleanField(default=True)

    class Meta:
        unique_together = ('usuario', 'access_point')


RESULT = [
    ('OK', 'OK'),
    ('ALREADY_USED', 'ALREADY_USED'),
    ('NOT_FOUND', 'NOT_FOUND'),
    ('DENIED', 'DENIED'),
    ('CANCELLED', 'CANCELLED'),
]

class ValidationLog(models.Model):
    """Bitácora de validaciones."""
    cuenta = models.ForeignKey('accounts.Cuenta', on_delete=models.CASCADE, related_name='validation_logs')
    evento = models.ForeignKey('events.Evento', on_delete=models.SET_NULL, null=True, blank=True)
    ticket = models.ForeignKey('orders.Ticket', on_delete=models.SET_NULL, null=True, blank=True)
    access_point = models.ForeignKey(AccessPoint, on_delete=models.SET_NULL, null=True, blank=True)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    result = models.CharField(max_length=16, choices=RESULT)
    note = models.CharField(max_length=160, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at',)


class PromoCode(models.Model):
    TIPOS = [
        ('percent', 'Porcentaje'),
        ('fixed', 'Monto fijo'),
    ]

    cuenta = models.ForeignKey("accounts.Cuenta", on_delete=models.CASCADE, related_name="promocodes")
    evento = models.ForeignKey("events.Evento", on_delete=models.CASCADE, related_name="promocodes")
    codigo = models.CharField(max_length=50, unique=True)
    tipo = models.CharField(max_length=10, choices=TIPOS)
    valor = models.PositiveIntegerField(help_text="Porcentaje o monto fijo en CLP según tipo.")
    usos_maximos = models.PositiveIntegerField(default=1)
    usos_actuales = models.PositiveIntegerField(default=0)
    activo = models.BooleanField(default=True)
    valido_desde = models.DateField(null=True, blank=True)
    valido_hasta = models.DateField(null=True, blank=True)

    def __str__(self):
        return f"{self.codigo} ({self.evento.nombre})"

    @property
    def disponible(self):
        """Retorna True si puede usarse."""
        hoy = timezone.localdate()
        if not self.activo:
            return False
        if self.valido_desde and hoy < self.valido_desde:
            return False
        if self.valido_hasta and hoy > self.valido_hasta:
            return False
        if self.usos_actuales >= self.usos_maximos:
            return False
        return True

    def registrar_uso(self):
        """Incrementa usos cuando una orden pagada lo aplica."""
        self.usos_actuales = models.F('usos_actuales') + 1
        self.save(update_fields=['usos_actuales'])

def generate_shared_code():
    return str(uuid.uuid4())

class SharedPurchaseCode(models.Model):
    """
    Código compartible N-1 generado al final de una compra.
    Entrega 100% de descuento sólo en entradas (excluye estacionamiento).
    """
    code = models.CharField(max_length=36, unique=True, default=generate_shared_code)

    orden = models.ForeignKey('orders.Orden', on_delete=models.CASCADE, related_name='shared_codes')
    evento = models.ForeignKey('events.Evento', on_delete=models.CASCADE)
    max_uses = models.PositiveIntegerField(default=0)   # N-1
    used_count = models.PositiveIntegerField(default=0)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)  # opcional

    @property
    def remaining_uses(self):
        return max(0, self.max_uses - self.used_count)

    def is_valid_now(self):
        if not self.active:
            return False
        if self.expires_at and timezone.now() > self.expires_at:
            return False
        return self.remaining_uses > 0      