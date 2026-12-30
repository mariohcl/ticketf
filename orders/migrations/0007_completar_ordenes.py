import uuid
from collections import Counter

from django.db import migrations


def completar(apps, schema_editor):
    """
    Las órdenes anteriores no guardaban estado ni montos. Ya tenían tickets emitidos,
    así que quedan como pagadas, con el precio actual de cada tipo.
    """
    Orden = apps.get_model("orders", "Orden")
    OrdenItem = apps.get_model("orders", "OrdenItem")

    for orden in Orden.objects.all():
        pedidos, precios = Counter(), {}
        for t in orden.tickets.select_related("tipo"):
            t.precio = 0 if t.tipo.is_free else max(0, int(t.tipo.precio))
            t.save(update_fields=["precio"])
            precios[t.tipo_id] = t.precio
            # Un ticket reemitido se pidió una sola vez
            if not t.replaced_by_id:
                pedidos[t.tipo_id] += 1

        for tipo_id, cantidad in pedidos.items():
            OrdenItem.objects.create(
                orden=orden, tipo_id=tipo_id, cantidad=cantidad, precio_unitario=precios[tipo_id]
            )

        orden.codigo = uuid.uuid4()
        orden.estado = "pagada"
        orden.pagada_en = orden.created_at
        orden.subtotal = orden.total = sum(precios[t] * n for t, n in pedidos.items())
        orden.save()


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0006_orden_estado_y_pago'),
    ]

    operations = [
        migrations.RunPython(completar, migrations.RunPython.noop),
    ]
