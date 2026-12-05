"""Cliente ligero para la API REST de Mercado Pago Perú (Yape y Checkout Pro)."""
import json
import urllib.error
import urllib.request
import uuid


API_BASE = 'https://api.mercadopago.com'


class MercadoPagoError(Exception):
    """Error controlado al comunicarse con la API de Mercado Pago."""


STATUS_DETAIL_MENSAJES = {
    'accredited': 'Pago aprobado y acreditado correctamente.',
    'pending_contingency': 'El pago está siendo procesado. Recibirás una confirmación pronto.',
    'pending_review_manual': 'El pago está en revisión por seguridad.',
    'cc_rejected_insufficient_amount': 'Fondos insuficientes.',
    'insufficient_amount': 'Fondos insuficientes en la cuenta Yape.',
    'required_call_for_authorize': 'El banco o Yape requiere autorización adicional para este pago.',
    'processing_error': 'Ocurrió un error al procesar el pago. Intenta nuevamente.',
    'invalid_card_token': 'El código de aprobación de Yape expiró o no es válido. Genera uno nuevo.',
    'max_attempts_exceeded': 'Se superó el número máximo de intentos. Intenta más tarde.',
    'bad_filled_card_data': 'Revisa el número de celular o el código de aprobación ingresado.',
    'cc_rejected_bad_filled_security_code': 'Código de seguridad inválido.',
    'cc_rejected_bad_filled_date': 'Fecha de vencimiento inválida.',
    'cc_rejected_other_reason': 'El pago fue rechazado por el emisor.',
}


def traducir_estado_detalle(status_detail, status=None):
    """Devuelve un mensaje en español amigable según status_detail de Mercado Pago."""
    if status_detail in STATUS_DETAIL_MENSAJES:
        return STATUS_DETAIL_MENSAJES[status_detail]
    if status == 'rejected':
        return f'El pago fue rechazado ({status_detail or "sin detalle"}).'
    if status in ('in_process', 'pending'):
        return 'El pago quedó pendiente de confirmación.'
    return 'No se pudo completar el pago. Verifica los datos e intenta nuevamente.'


def mapear_metodo_pago(payment_method_id, payment_type_id=''):
    """Convierte los identificadores de Mercado Pago al catálogo interno Pago.METODOS_PAGO."""
    pm = (payment_method_id or '').lower()
    pt = (payment_type_id or '').lower()
    if pm == 'yape':
        return 'YAPE_PLIN'
    if pt in ('credit_card', 'debit_card', 'prepaid_card'):
        return 'TARJETA'
    if pt == 'bank_transfer':
        return 'TRANSFERENCIA'
    return 'MERCADOPAGO'


def _mp_request(method, path, access_token, payload=None, idempotency_key=None, timeout=20):
    if not access_token:
        raise MercadoPagoError(
            'Falta configurar MERCADOPAGO_ACCESS_TOKEN en el archivo .env del proyecto.'
        )

    url = f'{API_BASE}{path}'
    headers = {
        'Authorization': f'Bearer {access_token}',
        'Content-Type': 'application/json',
        'Accept': 'application/json',
    }
    if idempotency_key:
        headers['X-Idempotency-Key'] = idempotency_key

    data = json.dumps(payload).encode('utf-8') if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode('utf-8')
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode('utf-8', errors='replace')
        try:
            err_json = json.loads(raw)
        except json.JSONDecodeError:
            err_json = {}

        # Extraer mensaje más útil posible de Mercado Pago (/v1/payments y /v1/orders)
        errors = err_json.get('errors') or []
        causes = err_json.get('cause') or []
        detalle_causa = ''
        if isinstance(errors, list) and errors:
            first_err = errors[0]
            if isinstance(first_err, dict):
                detalles = first_err.get('details') or []
                detalle_causa = (
                    '; '.join(str(d) for d in detalles)
                    if detalles
                    else (first_err.get('message') or first_err.get('code') or '')
                )
        elif isinstance(causes, list) and causes:
            first = causes[0]
            if isinstance(first, dict):
                detalle_causa = first.get('description') or first.get('code') or ''
        mensaje = detalle_causa or err_json.get('message') or f'Error HTTP {exc.code} de Mercado Pago.'
        raise MercadoPagoError(str(mensaje)) from exc
    except urllib.error.URLError as exc:
        raise MercadoPagoError(
            'No se pudo conectar con Mercado Pago. Verifica tu conexión a internet.'
        ) from exc


def crear_pago_yape(
    access_token,
    *,
    amount,
    token,
    description,
    email,
    external_reference,
    phone=None,
    dni=None,
):
    """Crea una orden sincrónica con Yape vía Orders API (/v1/orders) de Mercado Pago Perú."""
    monto_str = f'{float(amount):.2f}'
    payer = {
        'email': email,
        'entity_type': 'individual',
    }
    if dni and str(dni).isdigit() and len(str(dni)) == 8:
        payer['identification'] = {'type': 'DNI', 'number': str(dni)}
    if phone:
        solo_digitos = ''.join(ch for ch in str(phone) if ch.isdigit())
        if solo_digitos:
            payer['phone'] = {'area_code': '51', 'number': solo_digitos}

    payload = {
        'type': 'online',
        'processing_mode': 'automatic',
        'total_amount': monto_str,
        'external_reference': str(external_reference),
        'description': description,
        'payer': payer,
        'transactions': {
            'payments': [
                {
                    'amount': monto_str,
                    'payment_method': {
                        'id': 'yape',
                        'type': 'debit_card',
                        'token': token,
                    },
                }
            ]
        },
    }
    return _mp_request(
        'POST',
        '/v1/orders',
        access_token,
        payload=payload,
        idempotency_key=f'yape-{external_reference}-{uuid.uuid4()}',
    )


def crear_preferencia_checkout_pro(
    access_token,
    *,
    title,
    amount,
    external_reference,
    payer_email,
    back_urls,
):
    """Crea una preferencia de Checkout Pro y devuelve la respuesta con init_point."""
    payload = {
        'items': [
            {
                'id': str(external_reference),
                'title': title,
                'quantity': 1,
                'currency_id': 'PEN',
                'unit_price': round(float(amount), 2),
            }
        ],
        'payer': {
            'email': payer_email,
        },
        'external_reference': str(external_reference),
        'back_urls': back_urls,
        'statement_descriptor': 'COLEGIO ITI',
    }
    # auto_return solo es aceptado por Mercado Pago si la URL de retorno es HTTPS pública
    success_url = back_urls.get('success', '')
    if success_url.startswith('https://'):
        payload['auto_return'] = 'approved'

    return _mp_request(
        'POST',
        '/checkout/preferences',
        access_token,
        payload=payload,
    )


def consultar_pago(access_token, payment_id):
    """Consulta un pago en Mercado Pago para verificar su estado real antes de registrarlo."""
    return _mp_request('GET', f'/v1/payments/{payment_id}', access_token)
