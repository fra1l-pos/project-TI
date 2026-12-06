"""Emisor de eventos hacia n8n usando solo librería estándar.

Fail-safe: cualquier error de red, timeout o respuesta de n8n se captura y
no propaga excepcion, por lo que la app nunca se rompe si n8n est\u00e1 ca\u00eddo.
"""
import hashlib
import hmac
import json
import logging
import os
import time
import uuid
from datetime import datetime, timezone
from urllib import error, request

from django.conf import settings

logger = logging.getLogger("integraciones.n8n")


def _firmar(body: bytes) -> str:
    """HMAC-SHA256 del cuerpo con N8N_SECRET (endurecimiento opcional)."""
    secreto = getattr(settings, "N8N_SECRET", "") or ""
    return hmac.new(secreto.encode("utf-8"), body, hashlib.sha256).hexdigest()


def emitir_evento(event_type: str, data: dict, idempotency_key: str | None = None) -> bool:
    """Envía un evento JSON al webhook de n8n.

    Retorna True si n8n respondió 2xx. Retorna False (sin lanzar excepción)
    si n8n está deshabilitado, no está configurado, está caído o falló.
    """
    if not getattr(settings, "N8N_ENABLED", False):
        return False

    webhook_url = getattr(settings, "N8N_WEBHOOK_URL", "") or ""
    secreto = getattr(settings, "N8N_SECRET", "") or ""
    if not webhook_url or not secreto:
        logger.warning("n8n no configurado (URL o secreto faltante)")
        return False

    event_id = str(uuid.uuid4())
    ahora = datetime.now(timezone.utc).astimezone().isoformat()
    payload = {
        "event_id": event_id,
        "event_type": event_type,
        "version": "1.0",
        "occurred_at": ahora,
        "source": "portal-iti",
        "idempotency_key": idempotency_key or f"{event_type}:{event_id}",
        "data": data,
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    firma = _firmar(body)
    req = request.Request(
        webhook_url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "X-ITI-Secret": secreto,
            "X-ITI-Event": event_type,
            "X-ITI-Event-Id": event_id,
            "Idempotency-Key": payload["idempotency_key"],
            "X-ITI-Signature": f"sha256={firma}",
        },
    )
    try:
        timeout = float(getattr(settings, "N8N_TIMEOUT", 2) or 2)
        inicio = time.perf_counter()
        with request.urlopen(req, timeout=timeout) as resp:
            ok = 200 <= resp.status < 300
            dur_ms = (time.perf_counter() - inicio) * 1000
            logger.info(
                "n8n OK %s %s -> %s en %.0f ms",
                event_type, event_id, resp.status, dur_ms,
            )
            return ok
    except error.HTTPError as exc:
        logger.warning("n8n HTTPError %s %s -> %s", event_type, event_id, exc.code)
    except Exception as exc:  # timeouts, red, DNS, etc.
        logger.warning("n8n no disponible %s %s -> %s", event_type, event_id, exc)
    return False


def evento_pago_registrado(pago, origen: str) -> bool:
    """Evento `pago.registrado` para un pago del padre o del admin."""
    pension = pago.pension
    alumno = pension.alumno
    padre = alumno.padre
    return emitir_evento(
        "pago.registrado",
        {
            "pago_id": pago.id,
            "padre": {
                "id": padre.id,
                "nombre": f"{padre.first_name} {padre.last_name}".strip(),
                "telefono": padre.telefono or "",
                "email": padre.email or "",
                "telegram_chat_id": padre.telegram_chat_id or "",
            },
            "alumno": {
                "id": alumno.id,
                "nombre": f"{alumno.nombres} {alumno.apellidos}".strip(),
                "grado": alumno.grado,
            },
            "pension": {
                "id": pension.id,
                "mes": pension.mes,
                "mes_nombre": pension.get_mes_display(),
                "anio": pension.anio_academico.anio,
            },
            "monto": f"{pago.monto_pagado:.2f}",
            "metodo": pago.metodo_pago,
            "metodo_nombre": pago.get_metodo_pago_display(),
            "numero_operacion": pago.numero_operacion or "",
            "fecha_registro": pago.fecha_registro.isoformat(),
            "origen": origen,  # "ADMIN" | "PADRE"
        },
        idempotency_key=f"pago:{pago.id}",
    )
