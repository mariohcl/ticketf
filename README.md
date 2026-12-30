# Ticket-F

Venta de entradas y gestión de eventos en Django. Una productora publica su evento, el público compra con Webpay y recibe sus entradas con código QR, y el equipo las valida en la puerta desde el celular.

Es un proyecto de demostración: no está en producción y Webpay funciona en el ambiente de pruebas de Transbank, sin dinero real.

## Capturas

Todos los datos son ficticios.

| Evento | Compra |
| --- | --- |
| ![Página pública de un evento](capturas/evento.png) | ![Elección de entradas con código de descuento](capturas/compra.png) |

| Analítica | Validador |
| --- | --- |
| ![Ventas, asistencia y gráficos de un evento](capturas/analitica.png) | <img src="capturas/validador.png" alt="Entrada válida en el celular de la puerta" width="260"> |

## Qué hace

**Venta**
- Tipos de entrada con cupo, fechas de venta y preventa por fecha o por cantidad.
- Códigos de descuento, cortesías y estacionamiento con patente.
- Las entradas quedan apartadas 10 minutos mientras la persona paga con Webpay Plus.

**Después de la compra**
- Entradas en PDF por correo y en una página con su código QR.
- Cada persona puede poner su nombre, traspasar la entrada o recuperarla con su correo.

**Puerta**
- Validación con la cámara, con lector o a mano, con el resultado a pantalla completa.
- Accesos por puerta: cada persona del staff valida solo donde le toca.

**Organización**
- Varias productoras en un mismo sitio, cada una con sus eventos y su equipo.
- Devoluciones totales o por entrada, y avisos a los asistentes.
- Analítica, reporte financiero, informe en PDF y lista de asistentes en CSV.
- Registro de actividad y verificación en dos pasos.

## Cómo correrlo

Necesitas Python 3.11 o superior y Git.

**1. Descarga el proyecto y crea el entorno**

```bash
git clone https://github.com/mariohcl/ticketf.git
cd ticketf
python -m venv .venv
```

**2. Activa el entorno**

```powershell
# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1
```

```bash
# Linux o macOS
source .venv/bin/activate
```

**3. Instala, configura y carga los datos ficticios**

```bash
pip install -r requirements.txt
python -c "import shutil; shutil.copy('.env.example', '.env')"
python manage.py migrate
python manage.py datos_demo
python manage.py runserver
```

**4. Pruébalo**

- Comprar: <http://127.0.0.1:8000/orders/public/event/feria-demo/>. El código `DEMO10` descuenta $10.000.
- Panel: <http://127.0.0.1:8000/accounts/login/>. Entra con `admin@demo.cl`, o con `staff@demo.cl` para la puerta. La clave es `Demo-ticketf-2027`.
- Pago: usa las [tarjetas de prueba de Transbank](https://www.transbankdevelopers.cl/documentacion/como_empezar#tarjetas-de-prueba).

Los correos aparecen en la consola. Para entrar como superadministrador, crea un usuario con `python manage.py createsuperuser`.

**Pruebas automáticas**

```bash
python manage.py test
```

## Variables de entorno

Se leen del archivo `.env`. Si el servidor ya define una variable, manda la del servidor. Para probar en tu computador no hay que cambiar nada.

| Variable | Para qué sirve | Por defecto |
| --- | --- | --- |
| `SECRET_KEY` | Clave privada de Django. Obligatoria con `DEBUG=False` | — |
| `DEBUG` | Modo desarrollo. Nunca en producción | `False` |
| `ALLOWED_HOSTS` | Dominios del sitio, separados por coma | `127.0.0.1,localhost` |
| `CSRF_TRUSTED_ORIGINS` | Direcciones con `https://`, separadas por coma | — |
| `HTTPS` | Obliga a usar HTTPS y cookies seguras | `True` si `DEBUG=False` |
| `DETRAS_DE_PROXY` | `True` si Nginx o un balanceador recibe el HTTPS | `False` |
| `SITIO_URL` | Dirección del sitio, para los enlaces de algunos correos | `http://127.0.0.1:8000` |
| `CORREO_CONTACTO` | Correo que se muestra en el sitio y en las páginas legales. Vacío: no se muestra | — |
| `HSTS_SEGUNDOS` | Tiempo que el navegador recuerda que el sitio es solo HTTPS. Cuando todo funcione, `31536000` | `3600` |
| `HSTS_SUBDOMINIOS` | Aplica lo anterior a todos los subdominios | `False` |
| `DOS_PASOS_OBLIGATORIO` | Exige verificación en dos pasos a los administradores | `True` si `DEBUG=False` |
| `MESES_CONSERVAR_DATOS` | Meses que se guarda el correo del comprador después del evento | `12` |
| `DB_ENGINE` | `sqlite` o `postgres` | `sqlite` |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | Conexión a la base de datos | `db.sqlite3` |
| `EMAIL_HOST` | Servidor de correo. Vacío: se muestran en la consola | — |
| `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS`, `EMAIL_USE_SSL` | Datos del servidor de correo | puerto `587` con TLS |
| `DEFAULT_FROM_EMAIL` | Remitente de los correos | `no-reply@ticket-f.local` |
| `WEBPAY_AMBIENTE` | `integracion` o `produccion` | `integracion` |
| `WEBPAY_COMMERCE_CODE`, `WEBPAY_API_KEY` | Credenciales del comercio. Obligatorias en producción | las de prueba de Transbank |

## Estructura

| Carpeta | Contenido |
| --- | --- |
| `core/` | Configuración, archivos estáticos y utilidades comunes |
| `accounts/` | Usuarios, productoras, roles y seguridad |
| `events/` | Eventos |
| `tickets/` | Tipos de entrada, etapas de precio y descuentos |
| `orders/` | Compra, pagos, entradas, puerta, devoluciones y reportes |
| `public/` | Portada y páginas legales |
| `templates/` | Plantillas HTML |

## Publicarlo en un servidor

1. Define las variables de producción que están comentadas en `.env.example`: `DEBUG=False`, una `SECRET_KEY` propia, tu dominio, PostgreSQL y el servidor de correo.
2. Prepara el sitio y revisa la configuración:

   ```bash
   python manage.py migrate
   python manage.py collectstatic --noinput
   python manage.py check --deploy
   gunicorn core.wsgi:application --bind 127.0.0.1:8000
   ```

3. Pon delante un servidor web, como Nginx, que reciba el HTTPS, defina `X-Forwarded-Proto` y entregue las carpetas `staticfiles/` y `media/`.
4. Programa estas tareas con `cron`, desde la carpeta del proyecto:

   ```cron
   */10 * * * * .venv/bin/python manage.py revisar_ordenes
   0 4 * * *    .venv/bin/python manage.py limpiar_datos
   30 4 * * *   .venv/bin/python manage.py respaldar
   ```

| Comando | Para qué sirve |
| --- | --- |
| `revisar_ordenes` | Entrega las compras pagadas que quedaron pendientes, vence las demás y reintenta los correos |
| `limpiar_datos` | Borra los datos personales que ya no hacen falta. Con `--simular` solo los cuenta |
| `respaldar` | Guarda la base y las imágenes en `respaldos/`. Copia esa carpeta a otro lugar |
| `quitar_dos_pasos correo@ejemplo.cl` | Ayuda a un administrador que perdió su celular |

Para restaurar un respaldo, prueba primero en una base vacía:

```bash
# PostgreSQL
createdb ticketf_prueba
pg_restore --no-owner -d ticketf_prueba respaldos/ticketf-FECHA.dump

# SQLite, con el sitio apagado
cp respaldos/ticketf-FECHA.sqlite3 db.sqlite3

# Imágenes
tar xzf respaldos/ticketf-FECHA-media.tar.gz
```

## Autores

Proyecto de tesis de Mario Hernández y Johan Rivera.
