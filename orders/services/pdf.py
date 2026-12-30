# orders/services/pdf.py
from io import BytesIO

import qrcode
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas


def pdf_de_tickets(tickets) -> bytes:
    """Un PDF con una página por ticket."""
    buffer = BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    ancho, alto = A4
    c.setTitle("Tickets")

    for i, t in enumerate(tickets, start=1):
        c.setStrokeColor(colors.grey)
        c.roundRect(15*mm, alto - 100*mm, ancho - 30*mm, 85*mm, 4*mm, stroke=1, fill=0)

        lado = 60*mm
        c.drawImage(ImageReader(qrcode.make(str(t.code)).convert("RGB")), ancho - 20*mm - lado, alto - 85*mm, lado, lado)

        y = alto - 28*mm
        c.setFont("Helvetica-Bold", 16)
        c.drawString(22*mm, y, _corto(c, t.evento.nombre, "Helvetica-Bold", 16, ancho - 50*mm - lado))
        lineas = [t.tipo.nombre]
        if t.asistente_nombre:
            lineas.append(t.asistente_nombre)
        if t.evento.ubicacion:
            lineas.append(t.evento.ubicacion)
        dia = t.tipo.valid_day if t.tipo.access_policy == "un_dia" else None
        inicio, fin = dia or t.evento.fecha_inicio, dia or t.evento.fecha_termino
        if inicio:
            lineas.append(f"{inicio:%d-%m-%Y}" + (f" al {fin:%d-%m-%Y}" if fin and fin != inicio else ""))
        lineas.append(f"Orden #{t.orden_id} · Ticket #{t.id}")
        c.setFont("Helvetica", 11)
        for linea in lineas:
            y -= 8*mm
            c.drawString(22*mm, y, _corto(c, linea, "Helvetica", 11, ancho - 50*mm - lado))

        c.setFont("Helvetica", 8)
        c.drawString(22*mm, alto - 94*mm, "Muestra este código en la entrada. No lo compartas: sirve para una persona.")
        c.drawRightString(ancho - 15*mm, 12*mm, f"{i} de {len(tickets)}")
        c.showPage()

    c.save()
    return buffer.getvalue()


def _corto(c, texto, fuente, tamano, ancho):
    """Recorta el texto para que no se monte sobre el QR."""
    if c.stringWidth(texto, fuente, tamano) <= ancho:
        return texto
    while texto and c.stringWidth(texto + "…", fuente, tamano) > ancho:
        texto = texto[:-1]
    return texto + "…"
