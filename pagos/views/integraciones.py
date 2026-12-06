"""Endpoints de solo lectura para n8n (F3, T-015/T-016) y vinculación Telegram (F4).

Autenticación: cabecera `X-ITI-Token` == settings.N8N_API_TOKEN (solo lectura)
o `X-ITI-Secret` == settings.N8N_SECRET (vinculación).
Solo GET para lectura; POST solo para vinculación. No modifican datos de negocio.
"""
import json
from decimal import Decimal

from django.conf import settings
from django.db.models import Count, Sum
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from alumnos.models import Alumno
from pagos.models import AnioAcademico, Pago, PensionMensual
from usuarios.models import Usuario


def _es_valido_secret(request) -> bool:
    token = request.headers.get("X-ITI-Secret", "")
    return bool(settings.N8N_SECRET) and token == settings.N8N_SECRET


def _es_valido_api_token(request) -> bool:
    token = request.headers.get("X-ITI-Token", "")
    return bool(settings.N8N_API_TOKEN) and token == settings.N8N_API_TOKEN


def _anio_seleccionado(request):
    """Retorna (anio_id, anios). Sin año -> el más reciente."""
    anios = AnioAcademico.objects.order_by('-anio')
    anio_param = request.GET.get('anio')
    anio_id = None
    if anio_param and str(anio_param).isdigit():
        anio_id = int(anio_param)
        if not anios.filter(id=anio_id).exists():
            anio_id = None
    if anio_id is None and anios.exists():
        anio_id = anios.first().id
    return anio_id, anios


@require_http_methods(["GET"])
def deudores_json(request):
    """Alumnos con cuotas impagas del año seleccionado (JSON)."""
    if not _es_valido_api_token(request):
        return JsonResponse({"error": "No autorizado"}, status=401)

    anio_id, _ = _anio_seleccionado(request)
    pendientes = PensionMensual.objects.filter(pagado=False)
    if anio_id:
        pendientes = pendientes.filter(anio_academico_id=anio_id)

    filas = (pendientes
             .values('alumno')
             .annotate(n_cuotas=Count('id'), total=Sum('monto_deuda'))
             .order_by('-total'))

    alumnos = {
        a.id: a
        for a in Alumno.objects.filter(id__in=[f['alumno'] for f in filas])
        .select_related('padre')
    }
    deudores = []
    deuda_total = Decimal('0.00')
    for f in filas:
        a = alumnos.get(f['alumno'])
        if not a:
            continue
        total = f['total'] or Decimal('0.00')
        deuda_total += total
        deudores.append({
            'alumno_id': a.id,
            'alumno': f"{a.apellidos}, {a.nombres}",
            'grado': a.grado,
            'padre': f"{a.padre.first_name} {a.padre.last_name}".strip() if a.padre else "",
            'padre_telegram_chat_id': a.padre.telegram_chat_id or "" if a.padre else "",
            'n_cuotas': f['n_cuotas'],
            'total': str(total),
        })

    return JsonResponse({
        'anio': anio_id,
        'alumnos_con_deuda': len(deudores),
        'deuda_total': str(deuda_total),
        'deudores': deudores,
    })


@require_http_methods(["GET"])
def resumen_json(request):
    """Resumen semanal de cobranza y deuda (JSON)."""
    if not _es_valido_api_token(request):
        return JsonResponse({"error": "No autorizado"}, status=401)

    anio_id, _ = _anio_seleccionado(request)
    hoy = timezone.now().date()
    inicio_semana = hoy - timezone.timedelta(days=7)

    pagos_semana = Pago.objects.filter(fecha_registro__date__gte=inicio_semana)
    if anio_id:
        pagos_semana = pagos_semana.filter(pension__anio_academico_id=anio_id)

    pagos_registrados = pagos_semana.count()
    cobrado_semana = pagos_semana.aggregate(total=Sum('monto_pagado'))['total'] or Decimal('0.00')

    por_metodo = {}
    for metodo, _label in Pago.METODOS_PAGO:
        sub = pagos_semana.filter(metodo_pago=metodo)
        total = sub.aggregate(total=Sum('monto_pagado'))['total'] or Decimal('0.00')
        if total:
            por_metodo[metodo] = str(total)

    pendientes = PensionMensual.objects.filter(pagado=False)
    if anio_id:
        pendientes = pendientes.filter(anio_academico_id=anio_id)
    cuotas_pendientes = pendientes.count()
    deuda_total = pendientes.aggregate(total=Sum('monto_deuda'))['total'] or Decimal('0.00')
    alumnos_con_deuda = pendientes.values('alumno').distinct().count()

    anio_label = None
    if anio_id:
        obj = AnioAcademico.objects.filter(id=anio_id).first()
        anio_label = obj.anio if obj else None

    return JsonResponse({
        'anio': anio_id,
        'anio_label': anio_label,
        'periodo': f"semana-{hoy.isoformat()}",
        'cobrado_semana': str(cobrado_semana),
        'pagos_registrados': pagos_registrados,
        'alumnos_con_deuda': alumnos_con_deuda,
        'cuotas_pendientes': cuotas_pendientes,
        'deuda_total': str(deuda_total),
        'por_metodo': por_metodo,
    })


@csrf_exempt
@require_http_methods(["POST"])
def vincular_telegram(request):
    """Vincula el chat de Telegram de un padre mediante token y chat_id.

    Protegido por `X-ITI-Secret` == settings.N8N_SECRET (n8n lo envía).
    Body JSON: { "token": "<telegram_link_token>", "chat_id": "<chat_id>" }
    Busca el Usuario padre por token, guarda su telegram_chat_id y devuelve
    confirmación. Fail-safe: nunca lanza excepción al cliente.
    """
    if not _es_valido_secret(request):
        return JsonResponse({"error": "No autorizado"}, status=401)

    try:
        data = json.loads(request.body or b"{}")
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({"error": "Cuerpo JSON inválido"}, status=400)

    token = (data.get("token") or "").strip()
    chat_id = (data.get("chat_id") or "").strip()
    if not token or not chat_id:
        return JsonResponse({"error": "token y chat_id son obligatorios"}, status=400)

    try:
        padre = Usuario.objects.filter(
            telegram_link_token=token, es_padre=True
        ).first()
    except Exception:
        padre = None

    if not padre:
        return JsonResponse({"error": "Token de vinculación inválido"}, status=404)

    padre.telegram_chat_id = chat_id
    padre.save(update_fields=["telegram_chat_id"])

    nombre = f"{padre.first_name} {padre.last_name}".strip() or padre.username
    return JsonResponse({
        "ok": True,
        "vinculado": True,
        "padre_id": padre.id,
        "padre": nombre,
        "telegram_chat_id": padre.telegram_chat_id,
    })
