# 🎟️ Ticket-F — Sistema de Tickets y Gestión de Eventos

Ticket-F es una plataforma desarrollada en **Django** para la gestión completa de eventos, tickets, cuentas administradoras, checkout público y validación en terreno.

Permite:

* Administración de cuentas (empresas).
* Creación y edición de eventos.
* Tipos de tickets, descuentos, cupones y códigos de cortesía.
* Flujo completo de compra de tickets (checkout público).
* Panel de órdenes y detalle de tickets.
* Validación en terreno.
* Panel avanzado para superadmin.

---

# 🚀 1. Requisitos

* **Python 3.11** o superior
* **pip**
* **virtualenv** (opcional)
* SQLite (para desarrollo)
* Postgres (opcional para producción/AWS)

---

# 🗂 2. Estructura del proyecto

* `core/` → Configuración Django + settings
* `accounts/` → Usuarios, cuentas, roles, perfiles
* `events/` → Eventos
* `tickets/` → Tipos de ticket, descuentos
* `orders/` → Órdenes, tickets generados, validación
* `public/` → Checkout público del flujo comercial
* `templates/` → Vistas HTML
* `core/static/` → Archivos estáticos del proyecto
* `manage.py` → Ejecutable de Django
* `.env.example` → Variables de entorno base
* `requirements.txt` → Dependencias del proyecto

---

# 📦 3. Instalación del proyecto (local)

## 3.1. Clonar el repositorio

```bash
git clone https://github.com/mariohcl/ticketf.git
cd ticketf
```

---

## 3.2. Crear entorno virtual

```bash
python -m venv .venv
```

### Activar entorno virtual:

**Windows (PowerShell):**

```bash
.\.venv\Scripts\Activate.ps1
```

**Linux / macOS:**

```bash
source .venv/bin/activate
```

---

## 3.3. Instalar dependencias

```bash
pip install -r requirements.txt
```

---

## 3.4. Configurar variables de entorno

El repositorio incluye:

```
.env.example
```

Duplicar el archivo como `.env`:

### Windows:

```powershell
Copy-Item .env.example .env
```

### Linux/Mac:

```bash
cp .env.example .env
```

Para trabajar en tu computador no hay que cambiar nada. Estos son los valores básicos:

```env
SECRET_KEY=CAMBIAR_ESTE_VALOR
DEBUG=True
ALLOWED_HOSTS=127.0.0.1,localhost

DB_ENGINE=sqlite
DB_NAME=db.sqlite3
```

Para producción (AWS), cambiar a Postgres:

```env
DB_ENGINE=postgres
DB_NAME=nombre
DB_USER=usuario
DB_PASSWORD=contraseña
DB_HOST=host
DB_PORT=5432
```

Los correos se muestran en la consola mientras no definas `EMAIL_HOST`, y Webpay usa el ambiente de integración (pruebas, sin dinero real).

---

## 3.5. Aplicar migraciones

```bash
python manage.py migrate
```

---

## 3.6. Crear un superusuario

```bash
python manage.py createsuperuser
```

---

## 3.7. Cargar datos de prueba (opcional)

Crea una productora, un evento a la venta y usuarios ficticios, y muestra cómo entrar:

```bash
python manage.py datos_demo
```

---

## 3.8. Ejecutar el servidor

```bash
python manage.py runserver
```

Abrir:

```
http://127.0.0.1:8000/
```

---

# 🎨 4. Archivos estáticos y media

En `settings.py` se usa esta configuración:

```python
STATIC_URL = "/static/"

STATICFILES_DIRS = [
    BASE_DIR / "core" / "static",
]

STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
```

Para producción:

```bash
python manage.py collectstatic --noinput
```

---

# 🛠 5. Variables de entorno usadas por el proyecto

Se leen del archivo `.env`. Si el servidor ya define una variable, manda la del servidor.

| Variable | Para qué sirve | Por defecto |
| --- | --- | --- |
| `SECRET_KEY` | Clave privada de Django. Obligatoria con `DEBUG=False` | — |
| `DEBUG` | Modo desarrollo. Nunca en producción | `False` |
| `ALLOWED_HOSTS` | Dominios del sitio, separados por coma | `127.0.0.1,localhost` |
| `CSRF_TRUSTED_ORIGINS` | Direcciones con `https://`, separadas por coma | — |
| `HTTPS` | Obliga a usar HTTPS y cookies seguras | `True` si `DEBUG=False` |
| `DETRAS_DE_PROXY` | `True` si Nginx o un balanceador recibe el HTTPS | `False` |
| `SITIO_URL` | Dirección del sitio, para los enlaces de algunos correos | `http://127.0.0.1:8000` |
| `CORREO_CONTACTO` | Correo que se muestra en el sitio y en las páginas legales | `soporte@ticket-f.cl` |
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

---

# ☁️ 6. Deploy en AWS (resumen)

### 6.1. Crear servidor (Elastic Beanstalk, EC2 o Lightsail)

### 6.2. Configurar variables de entorno en AWS:

```
SECRET_KEY=xxxxx
DEBUG=False
ALLOWED_HOSTS=tu-dominio.com
CSRF_TRUSTED_ORIGINS=https://tu-dominio.com
DETRAS_DE_PROXY=True
DB_ENGINE=postgres
DB_NAME=xxxx
DB_USER=xxxx
DB_PASSWORD=xxxx
DB_HOST=xxxx.rds.amazonaws.com
DB_PORT=5432
EMAIL_HOST=smtp.tu_proveedor.com
EMAIL_HOST_USER=xxxx
EMAIL_HOST_PASSWORD=xxxx
```

Para crear una `SECRET_KEY`:

```bash
python -c "import secrets; print(secrets.token_urlsafe(50))"
```

### 6.3. Instalar dependencias

```bash
pip install -r requirements.txt
```

### 6.4. Migraciones

```bash
python manage.py migrate
```

### 6.5. Recolectar estáticos

```bash
python manage.py collectstatic --noinput
```

### 6.6. Ejecutar el proyecto con un servidor WSGI

Ejemplo:

```bash
gunicorn core.wsgi:application --bind 127.0.0.1:8000
```

Delante va un servidor web, como Nginx, que recibe el HTTPS, define `X-Forwarded-Proto` y entrega las carpetas `staticfiles/` y `media/`: con `DEBUG=False`, Django no las entrega.

### 6.7. Tareas programadas

Se programan con `cron` en el servidor, desde la carpeta del proyecto:

```cron
*/10 * * * * .venv/bin/python manage.py revisar_ordenes
0 4 * * *    .venv/bin/python manage.py limpiar_datos
30 4 * * *   .venv/bin/python manage.py respaldar
```

* `revisar_ordenes`: entrega las compras pagadas que quedaron pendientes, vence las demás y reintenta los correos que fallaron.
* `limpiar_datos`: borra los datos personales que ya no hacen falta. Con `--simular` solo los cuenta.
* `respaldar`: guarda la base y las imágenes en `respaldos/`. Hay que copiar esa carpeta a otro lugar.

### 6.8. Restaurar un respaldo

Prueba esto de vez en cuando en una base vacía, no en la de producción:

```bash
# PostgreSQL
createdb ticketf_prueba
pg_restore --no-owner -d ticketf_prueba respaldos/ticketf-FECHA.dump

# SQLite: con el sitio apagado, copiar el respaldo como db.sqlite3
cp respaldos/ticketf-FECHA.sqlite3 db.sqlite3

# Imágenes
tar xzf respaldos/ticketf-FECHA-media.tar.gz
```

### 6.9. Si un administrador pierde el celular

```bash
python manage.py quitar_dos_pasos correo@ejemplo.cl
```

---

# 📑 7. Notas adicionales

* El archivo `.gitignore` incluye exclusiones para `.venv`, `db.sqlite3`, `.env`, caché, media y estáticos compilados.
* El proyecto está preparado para que se ejecute sin modificaciones en cualquier PC con Python 3.

---

# 👥 8. Autores

Proyecto de tesis de Mario Hernández y Johan Rivera.

---

# 📄 9. Licencia

*(Agregar una licencia si corresponde.)*
