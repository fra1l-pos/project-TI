# Guía de Pruebas — Pasarela de Pagos (Mercado Pago Perú)

Esta guía resume cómo configurar y probar los pagos en línea (**Yape** y **Tarjetas Visa/Mastercard**) en el **Portal de Pagos Escolar** utilizando el entorno de pruebas (**Sandbox**) de **Mercado Pago Perú**, sin necesidad de tarjetas reales ni dinero real.

---

## 1. ¿Qué es cada dato del panel de Mercado Pago?

Al crear tu aplicación en [Mercado Pago Developers](https://www.mercadopago.com.pe/developers/panel/app) en modo **Prueba (Test)** verás varios datos:

| Dato en el panel | ¿Para qué sirve? | ¿Va en `.env`? |
| :--- | :--- | :---: |
| **Public Key** (`TEST-...` / `APP_USR-...`) | Llave pública usada por `MercadoPago.js` en el navegador para tokenizar pagos de Yape. | **Sí** |
| **Access Token** (`TEST-...` / `APP_USR-...`) | Llave privada usada por el backend de Django para cobrar y verificar pagos. | **Sí** |
| **Usuario de prueba + Contraseña + Código de verificación** | Cuenta ficticia de comprador para iniciar sesión dentro de **Checkout Pro** (en ventana de incógnito) sin usar tu cuenta real. | No |
| **Número de aplicación (App ID)** | Identificador interno de tu app dentro de Mercado Pago. | No |

---

## 2. Configuración del proyecto

1. Abre el archivo `.env` en la raíz del proyecto (este archivo está en `.gitignore` y **no se sube a Git**) y pega tus credenciales **de prueba**:

   ```env
   MERCADOPAGO_PUBLIC_KEY=tu_public_key_de_prueba
   MERCADOPAGO_ACCESS_TOKEN=tu_access_token_de_prueba
   ```

2. *(Opcional)* Siembra los datos de demostración (administrador, padres, alumnos y pensiones 2026):

   ```bash
   .venv/bin/python manage.py seed --reset
   ```

   **Credenciales demo del portal:**
   - **Administrativo:** `admin` / `admin123`
   - **Padre demo 1:** `padre.ejemplo` / `padre123` (2 hijos)
   - **Padre demo 2:** `45892134` / `45892134` (2 hijos)
   - **Padre demo 3:** `71234567` / `71234567` (1 hijo)

3. Inicia el servidor de desarrollo:

   ```bash
   .venv/bin/python manage.py runserver
   ```

---

## 3. Pruebas con Yape en línea (sin salir del portal)

Esta opción aparece en la pestaña **Pago en línea (Mercado Pago) → Pagar con Yape al instante** dentro de `/pagos/pagar/<pension_id>/`.

No necesitas iniciar sesión en Mercado Pago ni usar la app real de Yape. Utiliza estos **datos oficiales de prueba**:

| Escenario | Número de celular | Código de aprobación (OTP) | Resultado esperado |
| :--- | :---: | :---: | :--- |
| **Pago aprobado** | `111111111` | `123456` | Aprobado (`accredited`). Marca la pensión como **Pagada**, crea el `Pago` (`MP-YAPE-...`) y envía notificación al padre. |
| **Requiere autorización** | `111111112` | `123456` | Rechazado (`required_call_for_authorize`). La pensión sigue pendiente. |
| **Fondos insuficientes** | `111111113` | `123456` | Rechazado (`insufficient_amount`). Muestra mensaje de fondos insuficientes. |
| **Error de procesamiento** | `111111114` | `123456` | Rechazado (`processing_error`). |
| **Token inválido / expirado** | `111111115` | `123456` | Rechazado (`invalid_card_token`). |
| **Máximo de intentos** | `111111116` | `123456` | Rechazado (`max_attempts_exceeded`). |
| **Datos mal ingresados** | `111111117` | `123456` | Rechazado (`bad_filled_card_data`). |

> **Nota:** En el formulario de tu portal (con `DEBUG = True`), puedes hacer clic directamente sobre los números sugeridos (`111111111` o `111111113`) para autocompletar los campos.

---

## 4. Pruebas con Tarjetas ficticias (Checkout Pro)

Para probar pagos con tarjeta (Visa / Mastercard) u otros medios desde el botón **"Ir a Mercado Pago →"**:

1. **Abre tu portal en una ventana de incógnito** (importante para que Mercado Pago no detecte tu sesión personal real).
2. Si Mercado Pago te pide iniciar sesión, usa tu **Usuario de prueba (comprador)**, su contraseña y el código de verificación generados en el panel de Mercado Pago Developers.
3. Elige **Nueva tarjeta de crédito / débito** e ingresa cualquiera de estas tarjetas ficticias oficiales de Mercado Pago Perú:

### Tarjetas de prueba (Perú)

| Marca / Tipo | Número de tarjeta | Fecha de vencimiento | Código de seguridad (CVV) | Documento (DNI) |
| :--- | :---: | :---: | :---: | :---: |
| **Visa Crédito** | `4009 1753 3280 6176` | `11/30` *(cualquier fecha futura)* | `123` | `12345678` |
| **Visa Crédito (alt.)** | `4013 5406 8274 6260` | `11/30` | `123` | `12345678` |
| **Mastercard Crédito** | `5031 7557 3453 0604` | `11/30` | `123` | `12345678` |
| **Mastercard Débito** | `5178 7816 2220 2455` | `11/30` | `123` | `12345678` |

### Simular el resultado según el Nombre del Titular

En el campo **Nombre y apellido del titular** de la tarjeta, escribe una de estas palabras clave para controlar la respuesta:

| Nombre del titular | Resultado simulado |
| :---: | :--- |
| **`APRO`** | **Pago aprobado** (`accredited`). Al volver al portal, Django verifica el pago con la API y marca la cuota como **Pagada**. |
| **`FUND`** | **Rechazado** por fondos insuficientes. |
| **`SECU`** | **Rechazado** por código de seguridad (CVV) inválido. |
| **`EXPI`** | **Rechazado** por fecha de vencimiento inválida. |
| **`OTHE`** | **Rechazado** por error general del emisor. |
| **`CONT`** | **Pago pendiente** / en proceso de verificación. |

---

## 5. ¿Cómo protege el sistema contra errores de digitación?

- **Monto bloqueado desde el servidor:** tanto en Yape como en Checkout Pro, el importe (`S/ monto_deuda`) se lee directamente desde `PensionMensual` en la base de datos de Django; nunca se confía en un monto enviado por el navegador.
- **Verificación real antes de guardar:** al volver desde Checkout Pro (`/pagos/mercadopago/retorno/`), Django consulta directamente `GET https://api.mercadopago.com/v1/payments/<payment_id>` usando tu `Access Token` antes de marcar la cuota como pagada.
- **Registro automático y trazable:** al aprobarse el cobro, dentro de una transacción atómica (`transaction.atomic()`):
  1. Crea el registro en `Pago` con el código de operación real (`MP-YAPE-<id>` o `MP-<id>`).
  2. Cambia `pension.pagado = True`.
  3. Envía una `Notificacion` automática al apoderado.

---

## 6. Problemas comunes en pruebas

- **Aparece aviso de "Falta pegar tus tokens":** verifica que guardaste los valores en `.env` sin espacios alrededor del `=` y que reiniciaste `manage.py runserver`.
- **Error "No puedes pagarte a ti mismo" en Checkout Pro:** estás probando en el mismo navegador donde tienes abierta tu cuenta real de Mercado Pago. Abre una **ventana de incógnito** y usa tu usuario de prueba comprador.
- **No regresa automáticamente desde Checkout Pro en `localhost`:** Mercado Pago solo habilita `auto_return` sobre URLs `https://` públicas; en local (`http://127.0.0.1:8000`) solo haz clic en el botón **"Volver al sitio"** al finalizar el pago y Django procesará y verificará el cobro al instante.
