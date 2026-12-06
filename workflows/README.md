# workflows/ — Exportaciones de n8n

Aquí se guardan los workflows en JSON (importables/exportables, sin credenciales ni datos reales).
Los JSON usan **referencias a variables de entorno** (`$env.ITI_WEBHOOK_SECRET`,
`$env.ITI_API_TOKEN`); nunca contienen los secretos.

## Nombres

| Archivo | Workflow |
|---|---|
| `ITI - Pago registrado.json` | Webhook → validación de secreto → deduplicación → Telegram |
| `ITI - Recordatorio diario.json` | Schedule 08:00 → deudores → Telegram (uno por familia) |
| `ITI - Resumen semanal.json` | Schedule viernes 20:00 → resumen → Telegram (admin) |
| `ITI - Vincular Telegram.json` | Telegram Trigger → extraer `/start <token>` y `chat.id` → POST a Django → responder confirmación |

## Requisitos antes de importar

n8n 2.x bloquea `$env` en expresiones salvo que se arranque con
`N8N_BLOCK_ENV_ACCESS_IN_NODE=false`. Detén la instancia actual (Ctrl+C) y
arráncala de nuevo así (sin imprimir secretos):

```bash
cd ~/2026-II/integracion_final
set -a; source .env; set +a          # carga N8N_SECRET y N8N_API_TOKEN
export ITI_WEBHOOK_SECRET="$N8N_SECRET"
export ITI_API_TOKEN="$N8N_API_TOKEN"
export N8N_BLOCK_ENV_ACCESS_IN_NODE=false
export GENERIC_TIMEZONE="America/Lima"
npx n8n
```

| Variable de n8n | Debe coincidir con | Uso |
|---|---|---|
| `ITI_WEBHOOK_SECRET` | `N8N_SECRET` de Django | Validar `X-ITI-Secret` (WF-01 y WF-04) |
| `ITI_API_TOKEN` | `N8N_API_TOKEN` de Django | Header `X-ITI-Token` (WF-02/WF-03) |
| `TELEGRAM_BOT_USERNAME` | (opcional, default `divino_nino_iti_bot`) | Username del bot en el enlace de vinculación (WF-04 / perfil padre) |

Si `N8N_BLOCK_ENV_ACCESS_IN_NODE` no es `false`, `$env` queda vacío y WF-01
responderá `401` a todo (el IF exige que el secreto configurado no esté vacío).

## Importar

1. n8n → **Workflows** → **Import from File** → elige el JSON.
2. En cada nodo **Telegram**, selecciona la credencial **Telegram API** ya creada
   (`@divino_nino_iti_bot`). Los JSON no incluyen credenciales.
3. El `chat_id` del demo es `7422180563` (D-004). Cámbialo en los nodos Telegram
   si usas otro chat.
4. Guarda y activa el workflow. Para WF-01, la URL de producción es
   `http://127.0.0.1:5678/webhook/iti-eventos`.

## Detalles de implementación

- **WF-01:** valida `X-ITI-Secret` con un nodo IF antes de actuar. La
  deduplicación usa **Remove Duplicates v2** sobre `event_id` (salidas
  `Kept`/`Discarded`). Los duplicados responden `200` sin enviar Telegram.
  Los eventos válidos responden `200` y se enrutan por `event_type` con Switch.
- **WF-02:** `GET /pagos/integraciones/n8n/deudores/` (sin `anio` usa el año
  académico más reciente). Split Out separa `deudores` y envía un mensaje por
  familia al `padre_telegram_chat_id` del padre con fallback al chat fijo del
  demo (`7422180563`).
- **WF-03:** `GET /pagos/integraciones/n8n/resumen/` y envía el resumen al admin
  (chat fijo `7422180563`).
- **WF-04:** `Telegram Trigger` recibe el mensaje `/start <token>`, extrae el
  token y el `chat.id`, hace `POST` a
  `http://127.0.0.1:8001/pagos/integraciones/n8n/vincular-telegram/` con el
  header `X-ITI-Secret` y responde al padre con la confirmación de vinculación.
- Los tres workflows (WF-01/02/03) tienen `timezone: America/Lima`.
- No usan nodos de archivos ni de ejecución de comandos.

## Probar (sin poner el secreto en archivos)

```bash
# 1) Secreto inválido -> 401
curl -sS -o /dev/null -w "%{http_code}\n" -X POST \
  http://127.0.0.1:5678/webhook/iti-eventos \
  -H 'Content-Type: application/json' \
  -H 'X-ITI-Secret: incorrecto' \
  -d '{"event_id":"11111111-1111-4111-8111-111111111111","event_type":"pago.registrado","version":"1.0","source":"portal-iti","data":{}}'

# 2) Evento válido (exporta el secreto desde .env, no lo escribas aquí)
cd ~/2026-II/integracion_final
set -a; source .env; set +a
curl -sS -o /dev/null -w "%{http_code}\n" -X POST \
  http://127.0.0.1:5678/webhook/iti-eventos \
  -H 'Content-Type: application/json' \
  -H "X-ITI-Secret: $N8N_SECRET" \
  -d '{"event_id":"22222222-2222-4222-8222-222222222222","event_type":"pago.registrado","version":"1.0","occurred_at":"2026-12-03T18:30:00-05:00","source":"portal-iti","idempotency_key":"pago:demo","data":{"pago_id":1,"padre":{"id":1,"nombre":"Demo","telefono":"999999999","email":""},"alumno":{"id":1,"nombre":"Alumno Demo","grado":"3ro Primaria A"},"pension":{"id":1,"mes":3,"mes_nombre":"Marzo","anio":2026},"monto":"350.00","metodo":"EFECTIVO","metodo_nombre":"Efectivo","numero_operacion":"REC-000001","fecha_registro":"2026-12-03T18:29:55-05:00","origen":"ADMIN"}}'

# 3) Repetir el mismo event_id -> 200 sin segundo mensaje de Telegram
```

## Probar WF-04 (vinculación de padre)

1. El padre abre su **Perfil** (`/perfil-padre/`) y copia el enlace
   `https://t.me/divino_nino_iti_bot?start=<token>`.
2. Abre ese enlace en Telegram; el bot inicia un `/start <token>`.
3. WF-04 extrae el token y el `chat.id`, hace `POST` a Django con el secreto
   y responde al padre con la confirmación.
4. En Django, el padre queda con `telegram_chat_id` guardado; WF-01/WF-02
   le enviarán mensajes a ese chat (con fallback a `7422180563` si está vacío).

## Reglas

- Exportar desde n8n (Workflows → Download).
- Revisar que no incluya secretos (n8n exporta IDs de credenciales, no el token).
- No incluir datos personales en el JSON.
- No usar nodos de archivos/comandos.
