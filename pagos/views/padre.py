"""Vistas del portal del Padre / Apoderado."""
import json
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.decorators import login_required, user_passes_test
from django.views.decorators.http import require_POST
from django.core.paginator import Paginator
from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Prefetch
from django.http import JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone

from alumnos.models import Alumno
from pagos.models import Pago, PensionMensual
from pagos.forms import PagoForm
from pagos.mercadopago_service import (
    MercadoPagoError,
    consultar_pago,
    crear_pago_yape,
    crear_preferencia_checkout_pro,
    mapear_metodo_pago,
    traducir_estado_detalle,
)
from notificaciones.models import Notificacion
from notificaciones.services import evento_pago_registrado
from pagos.views import is_padre, MESES_NOMBRES


@login_required
@user_passes_test(is_padre)
def padre_dashboard(request):
    """Portal del padre: información de sus hijos y el historial de
    pensiones y pagos. Por defecto muestra el año escolar más reciente,
    con filtro para cambiar de año o ver todos."""
    hoy = timezone.now().date()
    alumnos = Alumno.objects.filter(padre=request.user).prefetch_related(
        Prefetch(
            'pensiones',
            queryset=PensionMensual.objects.select_related('anio_academico', 'pago')
                                           .order_by('-anio_academico__anio', 'mes'),
        )
    ).order_by('apellidos', 'nombres')

    # Años escolares disponibles para este padre (del más reciente al más antiguo)
    anios_disponibles = sorted(
        {p.anio_academico for a in alumnos for p in a.pensiones.all()},
        key=lambda anio: -anio.anio,
    )

    # Filtro de año: sin parámetro → año más reciente; 'todos' → todos los años
    anio_param = request.GET.get('anio')
    if anio_param == 'todos':
        anio_seleccionado = 'todos'
    elif anio_param and str(anio_param).isdigit():
        anio_id = int(anio_param)
        anio_seleccionado = anio_id if any(a.id == anio_id for a in anios_disponibles) else 'todos'
    else:
        anio_seleccionado = anios_disponibles[0].id if anios_disponibles else 'todos'

    if anio_seleccionado == 'todos':
        filtro_label = 'Todos los años'
    else:
        filtro_label = f"Año {dict((a.id, a.anio) for a in anios_disponibles).get(anio_seleccionado, '')}"

    hijos = []
    total_pendientes = 0
    total_adeudado = 0
    total_pagados = 0

    for alumno in alumnos:
        pensiones = list(alumno.pensiones.all())
        # Aplicar filtro de año (si no es 'todos')
        if anio_seleccionado != 'todos':
            pensiones = [p for p in pensiones if p.anio_academico_id == anio_seleccionado]

        # Agrupar por año académico con estadísticas de avance
        por_anio = {}
        for p in pensiones:
            datos = por_anio.setdefault(p.anio_academico, {
                'anio': p.anio_academico, 'pensiones': [], 'pagados': 0, 'pendientes': 0,
            })
            datos['pensiones'].append(p)
            if p.pagado:
                datos['pagados'] += 1
                total_pagados += 1
            else:
                datos['pendientes'] += 1

        anios = sorted(por_anio.values(), key=lambda d: -d['anio'].anio)
        for d in anios:
            d['total'] = d['pagados'] + d['pendientes']

        pendientes = [p for p in pensiones if not p.pagado]
        deuda_total = sum(p.monto_deuda for p in pendientes)
        total_pendientes += len(pendientes)
        total_adeudado += deuda_total

        hijos.append({
            'alumno': alumno,
            'mes_ingreso_nombre': MESES_NOMBRES.get(alumno.mes_ingreso, str(alumno.mes_ingreso)),
            'anios': anios,
            'pendientes': len(pendientes),
            'deuda_total': deuda_total,
        })

    # Notificaciones del padre (no leídas primero, luego leídas)
    notificaciones = Notificacion.objects.filter(padre=request.user).order_by('leido', '-fecha_envio')[:10]

    return render(request, 'padre/hijos.html', {
        'hijos': hijos,
        'hoy': hoy,
        'anios': anios_disponibles,
        'anio_seleccionado': anio_seleccionado,
        'filtro_label': filtro_label,
        'total_hijos': len(hijos),
        'total_pendientes': total_pendientes,
        'total_adeudado': total_adeudado,
        'total_pagados': total_pagados,
        'notificaciones': notificaciones,
    })


@login_required
@user_passes_test(is_padre)
def pendientes_pago(request):
    """Selección inteligente de pensión: elige el hijo, el año escolar
    (por defecto el más reciente) y el mes pendiente, y continúa al
    formulario de pago."""
    hijos = Alumno.objects.filter(padre=request.user).order_by('apellidos', 'nombres')

    # Estructura de datos para los selects dependientes (Hijo → Año → Mes)
    data = []
    for alumno in hijos:
        pensiones = PensionMensual.objects.filter(
            alumno=alumno, pagado=False
        ).select_related('anio_academico').order_by('-anio_academico__anio', 'mes')
        if not pensiones:
            continue
        por_anio = {}
        for p in pensiones:
            por_anio.setdefault(p.anio_academico, []).append(p)
        data.append({
            'alumno_id': alumno.id,
            'alumno': f'{alumno.apellidos}, {alumno.nombres}',
            'grado': alumno.grado,
            'anios': [
                {
                    'anio_id': anio.id,
                    'anio': anio.anio,
                    'meses': [
                        {
                            'id': p.id,
                            'mes': p.get_mes_display(),
                            'monto': str(p.monto_deuda),
                            'vencimiento': p.fecha_vencimiento.strftime('%d %b %Y'),
                        }
                        for p in pens
                    ],
                }
                for anio, pens in sorted(por_anio.items(), key=lambda kv: -kv[0].anio)
            ],
        })

    # Si ya eligió una pensión (GET ?pension=id), validarla y continuar al pago
    pension_id = request.GET.get('pension')
    if pension_id:
        if str(pension_id).isdigit():
            pension = get_object_or_404(
                PensionMensual.objects.filter(alumno__padre=request.user, pagado=False),
                id=int(pension_id),
            )
            return redirect('registrar_pago', pension_id=pension.id)
        messages.error(request, 'Selección no válida. Elige nuevamente la pensión.')

    return render(request, 'padre/pendientes.html', {
        'data': data,
        'tiene_pendientes': bool(data),
    })


@login_required
@user_passes_test(is_padre)
def registrar_pago(request, pension_id):
    """Formulario de pago para una pensión específica de un hijo del padre."""
    pension = get_object_or_404(
        PensionMensual.objects.select_related('alumno', 'anio_academico'),
        id=pension_id, alumno__padre=request.user,
    )

    if pension.pagado:
        messages.error(request, f'La pensión de {pension.get_mes_display()} de {pension.anio_academico.anio} ya se encuentra pagada.')
        return redirect('pendientes_pago')

    if request.method == 'POST':
        form = PagoForm(request.POST, request.FILES, pension=pension)
        if form.is_valid():
            try:
                with transaction.atomic():
                    pago = form.save(commit=False)
                    pago.pension = pension
                    pago.save()
                    pension.pagado = True
                    pension.save(update_fields=['pagado'])
                    transaction.on_commit(lambda: evento_pago_registrado(pago, "PADRE"))
                    # Confirmación automática al apoderado (C4)
                    nro_operacion = f", N° {pago.numero_operacion}" if pago.numero_operacion else ""
                    Notificacion.objects.create(
                        padre=request.user,
                        titulo='Pago registrado',
                        mensaje=(
                            f'Estimado(a) apoderado(a), su pago de S/ {pago.monto_pagado} '
                            f'({pension.get_mes_display()} {pension.anio_academico.anio}) '
                            f'ha sido registrado correctamente ({pago.get_metodo_pago_display()}{nro_operacion}). '
                            'Gracias por su puntualidad.'
                        ),
                    )
                messages.success(
                    request,
                    f'Pago de S/ {pago.monto_pagado} registrado correctamente '
                    f'({pension.get_mes_display()} {pension.anio_academico.anio}).'
                )
                return redirect('padre_dashboard')
            except IntegrityError:
                # Protección ante doble envío o pago simultáneo (pago es OneToOne)
                messages.error(request, 'Esta pensión ya fue pagada. Verifica tu historial.')
                return redirect('pendientes_pago')
    else:
        form = PagoForm(pension=pension)

    mp_public_key = settings.MERCADOPAGO_PUBLIC_KEY
    mp_configurado = bool(mp_public_key and settings.MERCADOPAGO_ACCESS_TOKEN)
    mp_email_defecto = request.user.email or f'{request.user.username}@colegio.edu.pe'

    return render(request, 'padre/registrar_pago.html', {
        'form': form,
        'pension': pension,
        'mp_public_key': mp_public_key,
        'mp_configurado': mp_configurado,
        'mp_email_defecto': mp_email_defecto,
        'debug': settings.DEBUG,
    })


def _registrar_pago_pasarela(pension, padre_user, monto, metodo_pago, numero_operacion):
    """Guarda un pago aprobado por pasarela de forma atómica e idempotente."""
    with transaction.atomic():
        pago = Pago.objects.create(
            pension=pension,
            monto_pagado=monto,
            metodo_pago=metodo_pago,
            numero_operacion=numero_operacion,
        )
        pension.pagado = True
        pension.save(update_fields=['pagado'])
        Notificacion.objects.create(
            padre=padre_user,
            titulo='Pago en línea aprobado',
            mensaje=(
                f'Estimado(a) apoderado(a), su pago en línea de S/ {pago.monto_pagado} '
                f'({pension.get_mes_display()} {pension.anio_academico.anio} — '
                f'{pension.alumno.nombres} {pension.alumno.apellidos}) '
                f'fue aprobado vía {pago.get_metodo_pago_display()} (Operación {numero_operacion}). '
                'Gracias por su puntualidad.'
            ),
        )
        transaction.on_commit(lambda: evento_pago_registrado(pago, "PADRE"))
        return pago


@login_required
@user_passes_test(is_padre)
@require_POST
def pagar_yape_mp(request, pension_id):
    """Procesa un cobro sincrónico con Yape vía Mercado Pago Checkout API."""
    pension = get_object_or_404(
        PensionMensual.objects.select_related('alumno', 'anio_academico'),
        id=pension_id,
        alumno__padre=request.user,
    )

    if pension.pagado:
        return JsonResponse(
            {'ok': False, 'error': 'Esta pensión ya se encuentra pagada.'},
            status=400,
        )

    try:
        body = json.loads(request.body.decode('utf-8'))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'ok': False, 'error': 'Datos de solicitud inválidos.'}, status=400)

    token = (body.get('token') or '').strip()
    phone = (body.get('phone') or '').strip()
    email = (body.get('email') or request.user.email or f'{request.user.username}@colegio.edu.pe').strip()

    if not token:
        return JsonResponse(
            {'ok': False, 'error': 'No se recibió el token de Yape. Intenta nuevamente.'},
            status=400,
        )

    descripcion = (
        f'Pensión {pension.get_mes_display()} {pension.anio_academico.anio} - '
        f'{pension.alumno.apellidos}, {pension.alumno.nombres}'
    )

    try:
        mp_resp = crear_pago_yape(
            settings.MERCADOPAGO_ACCESS_TOKEN,
            amount=pension.monto_deuda,
            token=token,
            description=descripcion,
            email=email,
            external_reference=f'pension-{pension.id}',
            phone=phone,
            dni=request.user.username,
        )
    except MercadoPagoError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)

    pagos_orden = (mp_resp.get('transactions') or {}).get('payments') or []
    primer_pago = pagos_orden[0] if pagos_orden and isinstance(pagos_orden[0], dict) else {}

    status_mp = (primer_pago.get('status') or mp_resp.get('status') or '').lower()
    status_detail = primer_pago.get('status_detail') or mp_resp.get('status_detail') or ''
    mp_id = primer_pago.get('id') or mp_resp.get('id')

    if status_mp in ('processed', 'approved'):
        numero_operacion = f'MP-YAPE-{mp_id}'
        try:
            _registrar_pago_pasarela(
                pension=pension,
                padre_user=request.user,
                monto=pension.monto_deuda,
                metodo_pago='YAPE_PLIN',
                numero_operacion=numero_operacion,
            )
        except IntegrityError:
            return JsonResponse(
                {'ok': False, 'error': 'Esta pensión ya fue registrada como pagada.'},
                status=400,
            )

        messages.success(
            request,
            f'¡Pago con Yape aprobado! S/ {pension.monto_deuda} '
            f'({pension.get_mes_display()} {pension.anio_academico.anio}) · Operación {numero_operacion}.',
        )
        return JsonResponse({
            'ok': True,
            'payment_id': mp_id,
            'redirect_url': reverse('padre_dashboard'),
        })

    return JsonResponse(
        {
            'ok': False,
            'status': status_mp,
            'status_detail': status_detail,
            'error': traducir_estado_detalle(status_detail, status_mp),
        },
        status=400,
    )


@login_required
@user_passes_test(is_padre)
@require_POST
def iniciar_checkout_pro(request, pension_id):
    """Crea una preferencia en Mercado Pago Checkout Pro y redirige a la pasarela."""
    pension = get_object_or_404(
        PensionMensual.objects.select_related('alumno', 'anio_academico'),
        id=pension_id,
        alumno__padre=request.user,
    )

    if pension.pagado:
        messages.info(request, 'Esta pensión ya se encuentra pagada.')
        return redirect('padre_dashboard')

    retorno_url = request.build_absolute_uri(reverse('mercadopago_retorno'))
    back_urls = {
        'success': retorno_url,
        'failure': f'{retorno_url}?resultado=fallido&pension_id={pension.id}',
        'pending': f'{retorno_url}?resultado=pendiente&pension_id={pension.id}',
    }

    titulo = (
        f'Pensión {pension.get_mes_display()} {pension.anio_academico.anio} - '
        f'{pension.alumno.nombres} {pension.alumno.apellidos}'
    )
    payer_email = request.user.email or f'{request.user.username}@colegio.edu.pe'

    try:
        pref = crear_preferencia_checkout_pro(
            settings.MERCADOPAGO_ACCESS_TOKEN,
            title=titulo,
            amount=pension.monto_deuda,
            external_reference=f'pension-{pension.id}',
            payer_email=payer_email,
            back_urls=back_urls,
        )
    except MercadoPagoError as exc:
        messages.error(request, f'No se pudo iniciar Mercado Pago: {exc}')
        return redirect('registrar_pago', pension_id=pension.id)

    url_pago = pref.get('init_point') or pref.get('sandbox_init_point')
    if not url_pago:
        messages.error(request, 'Mercado Pago no devolvió una URL de pago válida.')
        return redirect('registrar_pago', pension_id=pension.id)

    return redirect(url_pago)


@login_required
@user_passes_test(is_padre)
def mercadopago_retorno(request):
    """Recibe al padre al volver desde Checkout Pro, verifica el pago vía API y lo registra."""
    payment_id = (request.GET.get('payment_id') or request.GET.get('collection_id') or '').strip()
    resultado = request.GET.get('resultado', '')
    pension_id_param = request.GET.get('pension_id', '')

    if resultado == 'fallido' or not payment_id or payment_id == 'null':
        messages.error(request, 'El pago en Mercado Pago fue cancelado o rechazado.')
        if str(pension_id_param).isdigit():
            return redirect('registrar_pago', pension_id=int(pension_id_param))
        return redirect('pendientes_pago')

    try:
        mp_pago = consultar_pago(settings.MERCADOPAGO_ACCESS_TOKEN, payment_id)
    except MercadoPagoError as exc:
        messages.error(request, f'No se pudo verificar el pago en Mercado Pago: {exc}')
        return redirect('padre_dashboard')

    external_ref = str(mp_pago.get('external_reference') or '')
    if not external_ref.startswith('pension-') or not external_ref.replace('pension-', '').isdigit():
        messages.error(request, 'Referencia de pensión no reconocida.')
        return redirect('padre_dashboard')

    pension_id = int(external_ref.replace('pension-', ''))
    pension = get_object_or_404(
        PensionMensual.objects.select_related('alumno', 'anio_academico'),
        id=pension_id,
        alumno__padre=request.user,
    )

    status_mp = (mp_pago.get('status') or '').lower()
    status_detail = mp_pago.get('status_detail') or ''

    if status_mp == 'approved':
        if pension.pagado:
            messages.info(request, 'Este pago ya había sido registrado previamente.')
            return redirect('padre_dashboard')

        monto_pagado = Decimal(str(mp_pago.get('transaction_amount', pension.monto_deuda)))
        if monto_pagado < pension.monto_deuda:
            messages.error(request, 'El monto aprobado no coincide con el valor de la pensión.')
            return redirect('registrar_pago', pension_id=pension.id)

        metodo = mapear_metodo_pago(
            mp_pago.get('payment_method_id'),
            mp_pago.get('payment_type_id'),
        )
        numero_operacion = f'MP-{mp_pago.get("id", payment_id)}'

        try:
            _registrar_pago_pasarela(
                pension=pension,
                padre_user=request.user,
                monto=pension.monto_deuda,
                metodo_pago=metodo,
                numero_operacion=numero_operacion,
            )
            messages.success(
                request,
                f'¡Pago aprobado por Mercado Pago! S/ {pension.monto_deuda} '
                f'({pension.get_mes_display()} {pension.anio_academico.anio}) · Operación {numero_operacion}.',
            )
        except IntegrityError:
            messages.info(request, 'Este pago ya se encontraba registrado.')
        return redirect('padre_dashboard')

    if status_mp in ('in_process', 'pending'):
        messages.info(request, traducir_estado_detalle(status_detail, status_mp))
        return redirect('padre_dashboard')

    messages.error(request, traducir_estado_detalle(status_detail, status_mp))
    return redirect('registrar_pago', pension_id=pension.id)


@login_required
@user_passes_test(is_padre)
@require_POST
def marcar_notificacion_leida(request, notificacion_id):
    """Marca una notificación como leída."""
    notif = get_object_or_404(Notificacion, id=notificacion_id, padre=request.user)
    notif.leido = True
    notif.save(update_fields=['leido'])
    return redirect('padre_dashboard')


@login_required
@user_passes_test(is_padre)
def notificaciones_lista(request):
    """Página dedicada de notificaciones del padre con paginación."""
    notificaciones_qs = Notificacion.objects.filter(padre=request.user).order_by('leido', '-fecha_envio')
    
    # Estadísticas
    total = notificaciones_qs.count()
    no_leidas = notificaciones_qs.filter(leido=False).count()
    leidas = total - no_leidas
    
    # Paginación
    paginator = Paginator(notificaciones_qs, 20)
    page_number = request.GET.get('page')
    notificaciones = paginator.get_page(page_number)
    
    return render(request, 'padre/notificaciones.html', {
        'notificaciones': notificaciones,
        'total': total,
        'no_leidas': no_leidas,
        'leidas': leidas,
    })


@login_required
@user_passes_test(is_padre)
@require_POST
def marcar_todas_leidas(request):
    """Marca todas las notificaciones del padre como leídas."""
    Notificacion.objects.filter(padre=request.user, leido=False).update(leido=True)
    messages.success(request, 'Todas las notificaciones marcadas como leídas.')
    return redirect('notificaciones_lista')
