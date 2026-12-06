# Guía de integración Mercado Pago + n8n/Telegram

Guía práctica para poner en marcha el Portal de Pagos con pagos en línea (Mercado Pago: Yape y Checkout Pro), generación de recibos PDF y avisos automáticos a Telegram vía n8n.

---

## 1. Arquitectura general

La aplicación es un portal Django (Colegio ITI) con tres capas de integración:

### 1.1 Pagos manuales
El apoderado (padre) o el administrativo registra un pago en caja (efectivo, transferencia, voucher). Al guardar, Django crea el pago, marca la pensión como pagada, crea una notificación al padre y dispara el evento `pago.registrado` a n8n dentro de `transaction.on_commit(...)`, por lo que la app no se rompe si n8n está caído (fail-safe).

### 1.2 Mercado Pago (Yape y Checkout Pro)
- **Yape directo (Checkout API):** el apoderado ingresa su celular y el código de aprobación de 6 dígitos desde su app Yape. Mercado Pago valida el token y, si es aprobado, Django registra el pago y envía el evento a n8n.
- **Checkout Pro:** redirección a la pasarela segura de Mercado Pago (tarjetas, PagoEfectivo, saldo MP). Al retornar aprobado, Django verifica el pago vía API, lo registra y notifica a Telegram.

Ambos flujos usan `transaction.on_commit(lambda: evento_pago_registrado(pago, "PADRE"))` o `"ADMIN"` para que el evento se dispare solo después de que la transacción de base de datos confirme exitosamente.

### 1.3 Recibos PDF
Cada pago aprobado genera un recibo PDF descargable (`descargar_recibo_pdf`). Los administrativos pueden descargar cualquier recibo; los padres solo los de sus propios hijos.

### 1.4 n8n + Telegram (fail-safe)
n8n expone un webhook local (`127.0.0.1:5678`) que recibe eventos de Django. Django envía el evento solo si `N8N_ENABLED=True`; si n8n está apagado, la respuesta es silenciosa y la app sigue funcionando sin interrupciones. Los eventos posibles son `pago.registrado` y `recordatorio.moroso`.

---

## 2. Requisitos y configuración del entorno

### 2.1 Archivo `.env` (no versionar, permisos 600)

Copia `.env.example` a `.env` y completa con tus valores de prueba:

```
# --- Mercado Pago (credenciales de PRUEBA / Sandbox) ---
MERCADOPAGO_PUBLIC_KEY=<TU_PUBLIC_KEY_DE_PRUEBA>
MERCADOPAGO_ACCESS_TOKEN=<TU_ACCESS_TOKEN_DE_PRUEBA>

# --- Integración n8n ---
N8N_ENABLED=False
N8N_WEBHOOK_URL=http://127.0.0.1:5678/webhook/iti-eventos
N8N_SECRET=<secreto-compartido-largo-y-aleatorio>
N8N_TIMEOUT=2
N8N_API_TOKEN=<token-de-lectura-para-n8n>
```

- `N8N_ENABLED=False` por defecto: la app nunca intenta contactar a n8n a menos que lo actives explícitamente.
- `N8N_TIMEOUT=2`: llamada corta a n8n para no bloquear la app.
- Nunca subas `.env` al repositorio (está en `.gitignore`).

### 2.2 Dependencias

```
python -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install django openpyxl reportlab
```

---

## 3. Configuración de n8n y Bot de Telegram

### 3.1 Crear el bot en Telegram (BotFather)

1. Busca **@BotFather** en Telegram.
2. Envía `/newbot`, elige nombre y nombre de usuario (debe terminar en `bot`).
3. Guarda el **token del bot** (solo en n8n, nunca en Django).
4. Abre el bot y envíale `/start` para activarlo.

### 3.2 Obtener el chat_id

- Opción A: `https://api.telegram.org/bot<TOKEN>/getUpdates` y busca `"chat":{"id":...}`.
- Opción B: usa **@userinfobot**.

Sin `/start`, el bot no puede enviarte mensajes.

### 3.3 Levantar n8n (local, sin Docker)

```bash
export ITI_WEBHOOK_SECRET=<mismo-valor-que-N8N_SECRET>
export ITI_API_TOKEN=<mismo-valor-que-N8N_API_TOKEN>
export GENERIC_TIMEZONE=America/Lima
export N8N_BLOCK_ENV_ACCESS_IN_NODE=false

npx n8n
```

Abre `http://127.0.0.1:5678`, crea tu usuario/contraseña local.

### 3.4 Importar workflows

Desde la carpeta `workflows/`, importa en n8n UI los 4 archivos `ITI - *.json`:

| Workflow | Archivo | Disparador |
|----------|---------|------------|
| WF-01 | `ITI - Pago registrado.json` | Webhook `pago.registrado` → Telegram |
| WF-02 | `ITI - Recordatorio diario.json` | Schedule 08:00 → GET `/deudores/` → Telegram |
| WF-03 | `ITI - Resumen semanal.json` | Schedule viernes 20:00 → GET `/resumen/` → Telegram |
| WF-04 | `ITI - Vincular Telegram.json` | Telegram Trigger → POST `/vincular-telegram/` |

Activa cada workflow (toggle `Active`). Configura en n8n las credenciales de Telegram (API credential con el bot token) y las variables `ITI_WEBHOOK_SECRET`, `ITI_API_TOKEN`.

### 3.5 Vinculación de padres desde `/perfil-padre/`

1. El padre inicia sesión en el portal.
2. Va a **Perfil** (menú lateral) → `/perfil-padre/`.
3. Copia el enlace `t.me/<bot>?start=<token>` y lo abre en Telegram.
4. El bot (WF-04) valida el token y guarda el `telegram_chat_id` del padre en Django.
5. Desde entonces, los eventos de pago y recordatorios llegan a ese chat.

---

## 4. Puesta en marcha y prueba rápida E2E

Desde `/home/fran/2026-II/integracion_final/`:

```bash
# 1. Entorno virtual
python -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install django openpyxl reportlab

# 2. Configuración de entorno
cp .env.example .env
chmod 600 .env
# edita .env con MERCADOPAGO_* y N8N_* (placeholders genéricos)

# 3. Migraciones
.venv/bin/python manage.py migrate --noinput

# 4. Levantar servidor
.venv/bin/python manage.py runserver 127.0.0.1:8001
```

### 4.1 Verificar cobro manual

1. Inicia sesión como administrativo.
2. Ve a **Registrar Pago** → busca un padre y su hijo → selecciona la cuota pendiente.
3. Registra el pago (método, número de operación, comprobante).
4. Verifica que la pensión quede marcada como pagada y que se genere la notificación al padre.

### 4.2 Verificar Yape (Sandbox Mercado Pago)

1. Inicia sesión como padre.
2. Ve a **Pagar** → selecciona la cuota.
3. En "Pagar con Yape al instante", ingresa celular y código de aprobación de prueba (Sandbox).
4. Confirma el pago aprobado y verifica que se registre en el historial.
5. Descarga el recibo PDF desde el expediente del alumno.

### 4.3 Verificar Checkout Pro

1. Desde el panel del padre o del administrativo, elige "Tarjeta u otros medios (Mercado Pago)".
2. Se abre la pasarela de Mercado Pago. Completa el pago en modo Sandbox.
3. Al retornar, Django verifica el pago vía API y lo registra automáticamente.

### 4.4 Verificar notificación a Telegram

1. Con n8n arrancado y `N8N_ENABLED=True`, registra un pago (origen PADRE o ADMIN).
2. n8n recibe el webhook `pago.registrado` (WF-01) y envía el mensaje a Telegram.
3. Confirma que el mensaje llega al chat vinculado del padre.

### 4.5 Verificar fail-safe (n8n apagado)

1. Detén n8n.
2. Registra un pago normalmente.
3. El pago se guarda (302 redirect), Django no explota y el log muestra `n8n no disponible`.

---

## 5. Comandos de verificación

```bash
.venv/bin/python manage.py check        # 0 issues
.venv/bin/python manage.py test         # todos los tests OK
.venv/bin/python manage.py runserver 127.0.0.1:8001
```

---

## 6. Detener todo

```bash
# Django: Ctrl+C en su terminal
# n8n: Ctrl+C en su terminal
# o si quedaron en segundo plano:
pkill -f "manage.py runserver 127.0.0.1:8001"
pkill -f "n8n"
```

---

### Notas de seguridad

- Los secretos (`N8N_SECRET`, `N8N_API_TOKEN`, `MERCADOPAGO_ACCESS_TOKEN`) viven solo en `.env` (permisos 600, ignorado por Git).
- El token de Telegram vive solo en las credenciales de n8n, nunca en Django.
- No expongas puertos a Internet: n8n en `127.0.0.1:5678`, Django en `127.0.0.1:8001`.
- Usa solo datos de prueba/demo; no datos reales de menores.