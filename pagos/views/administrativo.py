"""Vistas del panel administrativo (personal del colegio)."""
import datetime
import json
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.decorators import login_required, user_passes_test
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.http import Http404, HttpResponse, JsonResponse
from django.db import IntegrityError, transaction
from django.db.models import Q, Count, Sum, Prefetch
from django.utils import timezone

from alumnos.models import Alumno
from usuarios.models import Usuario
from pagos.models import Pago, PensionMensual, AnioAcademico
from pagos.forms import AnioAcademicoForm, AdminPagoForm
from pagos.mercadopago_service import (
    MercadoPagoError,
    consultar_pago,
    crear_pago_yape,
    crear_preferencia_checkout_pro,
    mapear_metodo_pago,
    traducir_estado_detalle,
)
from pagos.recibo_pdf import generar_recibo_pdf_bytes
from notificaciones.models import Notificacion
from notificaciones.services import emitir_evento, evento_pago_registrado
from pagos.views import is_admin


def anio_filtrado(request):
    """Determina el año escolar a mostrar: por defecto el más reciente.
    Retorna (anio_id —o None para 'todos—, queryset de años)."""
    anios = AnioAcademico.objects.order_by('-anio')
    anio_param = request.GET.get('anio')
    if anio_param == 'todos':
        return None, anios
    if anio_param and str(anio_param).isdigit():
        anio_id = int(anio_param)
        if anios.filter(id=anio_id).exists():
            return anio_id, anios
    # Por defecto: el año escolar más reciente
    return (anios.first().id if anios.exists() else None), anios


@login_required
def admin_dashboard(request):
    # Si un padre llega aquí (ej. tras el login), lo redirigimos a su portal
    if request.user.es_padre:
        return redirect('padre_dashboard')

    anio_id, anios = anio_filtrado(request)

    total_alumnos = Alumno.objects.filter(activo=True).count()

    pendientes = PensionMensual.objects.filter(pagado=False)
    if anio_id:
        pendientes = pendientes.filter(anio_academico_id=anio_id)
        pagos_recientes = Pago.objects.filter(pension__anio_academico_id=anio_id).order_by('-fecha_registro')[:5]
        anio_label = f"Año {AnioAcademico.objects.get(id=anio_id).anio}"
    else:
        pagos_recientes = Pago.objects.order_by('-fecha_registro')[:5]
        anio_label = 'Todos los años'

    pensiones_pendientes = pendientes.count()
    alumnos_con_deuda = pendientes.values('alumno').distinct().count()

    context = {
        'total_alumnos': total_alumnos,
        'pagos_recientes': pagos_recientes,
        'pensiones_pendientes': pensiones_pendientes,
        'alumnos_con_deuda': alumnos_con_deuda,
        'anios': anios,
        'anio_seleccionado': anio_id,
        'anio_label': anio_label,
    }
    return render(request, 'administrador/pagos_dashboard.html', context)


@login_required
@user_passes_test(is_admin)
def crear_anio(request):
    if request.method == 'POST':
        form = AnioAcademicoForm(request.POST)
        if form.is_valid():
            anio_obj = form.save()

            # Generar pensiones de Marzo a Diciembre para los alumnos activos
            alumnos_activos = Alumno.objects.filter(activo=True)
            pensiones_creadas = 0
            for alumno in alumnos_activos:
                mes_inicio = max(3, alumno.mes_ingreso)
                for mes in range(mes_inicio, 13):
                    # Día 28 como fecha de vencimiento referencial
                    fecha_venc = datetime.date(anio_obj.anio, mes, 28)
                    _, created = PensionMensual.objects.get_or_create(
                        alumno=alumno,
                        anio_academico=anio_obj,
                        mes=mes,
                        defaults={
                            'monto_deuda': anio_obj.pension_base,
                            'fecha_vencimiento': fecha_venc,
                            'pagado': False
                        }
                    )
                    if created:
                        pensiones_creadas += 1

            if pensiones_creadas > 0:
                messages.success(request, f'¡Año Académico {anio_obj.anio} aperturado con éxito! Se generaron {pensiones_creadas} pensiones para los alumnos activos.')
            else:
                messages.success(request, f'¡Año Académico {anio_obj.anio} aperturado con éxito!')
            # Cargar el panel en el año escolar recién creado (el más reciente)
            return redirect(f"{reverse('admin_dashboard')}?anio={anio_obj.id}")
    else:
        form = AnioAcademicoForm()

    return render(request, 'administrador/pagos_crear_anio.html', {'form': form})


@login_required
@user_passes_test(is_admin)
def pensiones_alumno(request, alumno_id):
    """Redirige al nuevo apartado unificado de Expedientes de Pago con el alumno preseleccionado."""
    alumno = get_object_or_404(Alumno, id=alumno_id)
    anio_param = request.GET.get('anio')
    url = f"{reverse('expedientes_pago')}?alumno={alumno.id}"
    if anio_param:
        url += f"&anio={anio_param}"
    return redirect(url)


@login_required
@user_passes_test(is_admin)
def registrar_pago_admin(request):
    """Vista dedicada para que el administrativo registre pagos:
    - Permite buscar por Padre/Apoderado (DNI, nombre, teléfono) y elegir cualquiera de sus hijos.
    - O buscar directamente a un Hijo/Alumno y visualizar todos los datos de su padre y hermanos.
    - Permite seleccionar la cuota pendiente y registrar el pago en la misma pantalla."""
    hoy = timezone.now().date()
    anio_id, anios = anio_filtrado(request)

    initial_padre_id = request.GET.get('padre')
    initial_alumno_id = request.GET.get('alumno')
    initial_pension_id = request.GET.get('pension')
    form_errors = []
    post_values = {}

    if request.method == 'POST':
        pension_id_raw = (request.POST.get('pension_id') or '').strip()
        post_values = {
            'metodo_pago': request.POST.get('metodo_pago', 'EFECTIVO'),
            'numero_operacion': request.POST.get('numero_operacion', ''),
            'monto_pagado': request.POST.get('monto_pagado', ''),
        }
        if not pension_id_raw.isdigit():
            messages.error(request, 'Selecciona primero una cuota pendiente para registrar el pago.')
        else:
            pension = get_object_or_404(
                PensionMensual.objects.select_related('alumno__padre', 'anio_academico'),
                id=int(pension_id_raw),
            )
            initial_pension_id = str(pension.id)
            initial_alumno_id = str(pension.alumno_id)
            initial_padre_id = str(pension.alumno.padre_id)

            if pension.pagado:
                messages.error(
                    request,
                    f'La pensión de {pension.get_mes_display()} {pension.anio_academico.anio} '
                    f'de {pension.alumno} ya figura como pagada.'
                )
                return redirect(
                    f"{reverse('registrar_pago_admin')}?alumno={pension.alumno_id}&anio={pension.anio_academico_id}"
                )

            form = AdminPagoForm(request.POST, request.FILES, pension=pension)
            if form.is_valid():
                try:
                    with transaction.atomic():
                        pago = form.save(commit=False)
                        pago.pension = pension
                        pago.save()
                        pension.pagado = True
                        pension.save(update_fields=['pagado'])
                        transaction.on_commit(lambda: evento_pago_registrado(pago, "ADMIN"))

                        nro_op = f", N° {pago.numero_operacion}" if pago.numero_operacion else ""
                        Notificacion.objects.create(
                            padre=pension.alumno.padre,
                            titulo='Pago registrado en administración',
                            mensaje=(
                                f'Estimado(a) apoderado(a), se registró el pago de S/ {pago.monto_pagado} '
                                f'correspondiente a {pension.get_mes_display()} {pension.anio_academico.anio} '
                                f'del alumno(a) {pension.alumno.nombres} {pension.alumno.apellidos} '
                                f'({pago.get_metodo_pago_display()}{nro_op}).'
                            ),
                        )
                    messages.success(
                        request,
                        f'¡Pago registrado! {pension.alumno.apellidos}, {pension.alumno.nombres} — '
                        f'{pension.get_mes_display()} {pension.anio_academico.anio} por S/ {pago.monto_pagado} '
                        f'({pago.get_metodo_pago_display()} · N° {pago.numero_operacion}).'
                    )
                    return redirect(
                        f"{reverse('registrar_pago_admin')}?alumno={pension.alumno_id}&anio={pension.anio_academico_id}"
                    )
                except IntegrityError:
                    messages.error(request, 'Esta cuota ya fue pagada previamente.')
                    return redirect(
                        f"{reverse('registrar_pago_admin')}?alumno={pension.alumno_id}&anio={pension.anio_academico_id}"
                    )
            else:
                for field, errs in form.errors.items():
                    for e in errs:
                        form_errors.append(e)

    # Construir estructura de padres -> hijos -> pensiones para búsqueda e interactividad instantánea
    familias_data = _construir_familias_data(anio_id, hoy)

    if anio_id:
        anio_label = f"Año {AnioAcademico.objects.get(id=anio_id).anio}"
    else:
        anio_label = 'Todos los años'

    mp_public_key = settings.MERCADOPAGO_PUBLIC_KEY
    mp_configurado = bool(mp_public_key and settings.MERCADOPAGO_ACCESS_TOKEN)

    context = {
        'familias_data': familias_data,
        'anios': anios,
        'anio_seleccionado': anio_id,
        'anio_label': anio_label,
        'initial_padre_id': int(initial_padre_id) if str(initial_padre_id).isdigit() else None,
        'initial_alumno_id': int(initial_alumno_id) if str(initial_alumno_id).isdigit() else None,
        'initial_pension_id': int(initial_pension_id) if str(initial_pension_id).isdigit() else None,
        'form_errors': form_errors,
        'post_values': post_values,
        'metodos_pago': [
            ('EFECTIVO', 'Efectivo'),
            ('YAPE_PLIN', 'Yape / Plin'),
            ('TRANSFERENCIA', 'Transferencia Bancaria'),
        ],
        'mp_public_key': mp_public_key,
        'mp_configurado': mp_configurado,
        'debug': settings.DEBUG,
    }
    return render(request, 'administrador/pagos_registrar.html', context)


def _registrar_pago_pasarela_admin(pension, monto, metodo_pago, numero_operacion):
    """Registra un pago aprobado por pasarela desde administración y notifica al apoderado."""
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
            padre=pension.alumno.padre,
            titulo='Pago en línea registrado en administración',
            mensaje=(
                f'Estimado(a) apoderado(a), se completó el pago en línea de S/ {pago.monto_pagado} '
                f'correspondiente a {pension.get_mes_display()} {pension.anio_academico.anio} '
                f'del alumno(a) {pension.alumno.nombres} {pension.alumno.apellidos} '
                f'({pago.get_metodo_pago_display()} · Operación {numero_operacion}).'
            ),
        )
        transaction.on_commit(lambda: evento_pago_registrado(pago, "ADMIN"))
        return pago


@login_required
@user_passes_test(is_admin)
@require_POST
def pagar_yape_admin(request, pension_id):
    """Permite al administrativo cobrar la cuota de cualquier estudiante con Yape (Mercado Pago)."""
    pension = get_object_or_404(
        PensionMensual.objects.select_related('alumno__padre', 'anio_academico'),
        id=pension_id,
    )

    if pension.pagado:
        return JsonResponse({'ok': False, 'error': 'Esta pensión ya se encuentra pagada.'}, status=400)

    try:
        body = json.loads(request.body.decode('utf-8'))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'ok': False, 'error': 'Datos de solicitud inválidos.'}, status=400)

    token = (body.get('token') or '').strip()
    phone = (body.get('phone') or '').strip()
    padre = pension.alumno.padre
    email = (body.get('email') or padre.email or f'{padre.username}@colegio.edu.pe').strip()

    if not token:
        return JsonResponse({'ok': False, 'error': 'No se recibió el token de Yape.'}, status=400)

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
            dni=padre.username,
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
            pago = _registrar_pago_pasarela_admin(
                pension=pension,
                monto=pension.monto_deuda,
                metodo_pago='YAPE_PLIN',
                numero_operacion=numero_operacion,
            )
        except IntegrityError:
            return JsonResponse({'ok': False, 'error': 'Esta pensión ya fue registrada como pagada.'}, status=400)

        messages.success(
            request,
            f'¡Pago con Yape aprobado! {pension.alumno.apellidos}, {pension.alumno.nombres} — '
            f'{pension.get_mes_display()} {pension.anio_academico.anio} por S/ {pension.monto_deuda} '
            f'(Operación {numero_operacion}).',
        )
        return JsonResponse({
            'ok': True,
            'payment_id': mp_id,
            'recibo_url': reverse('descargar_recibo_pdf', args=[pago.id]),
            'redirect_url': f"{reverse('expedientes_pago')}?alumno={pension.alumno_id}",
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
@user_passes_test(is_admin)
@require_POST
def iniciar_checkout_pro_admin(request, pension_id):
    """Inicia Checkout Pro de Mercado Pago desde administración para la pensión de cualquier alumno."""
    pension = get_object_or_404(
        PensionMensual.objects.select_related('alumno__padre', 'anio_academico'),
        id=pension_id,
    )

    if pension.pagado:
        messages.info(request, 'Esta pensión ya figura como pagada.')
        return redirect(f"{reverse('expedientes_pago')}?alumno={pension.alumno_id}")

    retorno_url = request.build_absolute_uri(reverse('mercadopago_retorno_admin'))
    back_urls = {
        'success': retorno_url,
        'failure': f'{retorno_url}?resultado=fallido&pension_id={pension.id}&alumno_id={pension.alumno_id}',
        'pending': f'{retorno_url}?resultado=pendiente&pension_id={pension.id}&alumno_id={pension.alumno_id}',
    }

    titulo = (
        f'Pensión {pension.get_mes_display()} {pension.anio_academico.anio} - '
        f'{pension.alumno.nombres} {pension.alumno.apellidos}'
    )
    padre = pension.alumno.padre
    payer_email = padre.email or f'{padre.username}@colegio.edu.pe'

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
        return redirect(f"{reverse('registrar_pago_admin')}?alumno={pension.alumno_id}&pension={pension.id}")

    url_pago = pref.get('init_point') or pref.get('sandbox_init_point')
    if not url_pago:
        messages.error(request, 'Mercado Pago no devolvió una URL de pago válida.')
        return redirect(f"{reverse('registrar_pago_admin')}?alumno={pension.alumno_id}&pension={pension.id}")

    return redirect(url_pago)


@login_required
@user_passes_test(is_admin)
def mercadopago_retorno_admin(request):
    """Verifica el pago al volver desde Checkout Pro en el portal administrativo."""
    payment_id = (request.GET.get('payment_id') or request.GET.get('collection_id') or '').strip()
    resultado = request.GET.get('resultado', '')
    alumno_id_param = request.GET.get('alumno_id', '')
    pension_id_param = request.GET.get('pension_id', '')

    if resultado == 'fallido' or not payment_id or payment_id == 'null':
        messages.error(request, 'El pago en Mercado Pago fue cancelado o rechazado.')
        if str(alumno_id_param).isdigit() and str(pension_id_param).isdigit():
            return redirect(
                f"{reverse('registrar_pago_admin')}?alumno={alumno_id_param}&pension={pension_id_param}"
            )
        return redirect('registrar_pago_admin')

    try:
        mp_pago = consultar_pago(settings.MERCADOPAGO_ACCESS_TOKEN, payment_id)
    except MercadoPagoError as exc:
        messages.error(request, f'No se pudo verificar el pago en Mercado Pago: {exc}')
        return redirect('registrar_pago_admin')

    external_ref = str(mp_pago.get('external_reference') or '')
    if not external_ref.startswith('pension-') or not external_ref.replace('pension-', '').isdigit():
        messages.error(request, 'Referencia de pensión no reconocida.')
        return redirect('registrar_pago_admin')

    pension_id = int(external_ref.replace('pension-', ''))
    pension = get_object_or_404(
        PensionMensual.objects.select_related('alumno__padre', 'anio_academico'),
        id=pension_id,
    )

    status_mp = (mp_pago.get('status') or '').lower()
    status_detail = mp_pago.get('status_detail') or ''

    if status_mp == 'approved':
        if pension.pagado:
            messages.info(request, 'Este pago ya había sido registrado previamente.')
            return redirect(f"{reverse('expedientes_pago')}?alumno={pension.alumno_id}")

        monto_pagado = Decimal(str(mp_pago.get('transaction_amount', pension.monto_deuda)))
        if monto_pagado < pension.monto_deuda:
            messages.error(request, 'El monto aprobado no coincide con la deuda de la pensión.')
            return redirect(f"{reverse('registrar_pago_admin')}?alumno={pension.alumno_id}&pension={pension.id}")

        metodo = mapear_metodo_pago(
            mp_pago.get('payment_method_id'),
            mp_pago.get('payment_type_id'),
        )
        numero_operacion = f'MP-{mp_pago.get("id", payment_id)}'

        try:
            _registrar_pago_pasarela_admin(
                pension=pension,
                monto=pension.monto_deuda,
                metodo_pago=metodo,
                numero_operacion=numero_operacion,
            )
            messages.success(
                request,
                f'¡Pago aprobado por Mercado Pago! {pension.alumno.apellidos}, {pension.alumno.nombres} — '
                f'{pension.get_mes_display()} {pension.anio_academico.anio} por S/ {pension.monto_deuda} '
                f'(Operación {numero_operacion}).',
            )
        except IntegrityError:
            messages.info(request, 'Este pago ya se encontraba registrado.')
        return redirect(f"{reverse('expedientes_pago')}?alumno={pension.alumno_id}")

    if status_mp in ('in_process', 'pending'):
        messages.info(request, traducir_estado_detalle(status_detail, status_mp))
        return redirect(f"{reverse('expedientes_pago')}?alumno={pension.alumno_id}")

    messages.error(request, traducir_estado_detalle(status_detail, status_mp))
    return redirect(f"{reverse('registrar_pago_admin')}?alumno={pension.alumno_id}&pension={pension.id}")


@login_required
def descargar_recibo_pdf(request, pago_id):
    """Genera y devuelve el Recibo de Pago oficial en PDF.
    - Administrativos: pueden descargar cualquier recibo.
    - Padres/Apoderados: solo pueden descargar recibos de sus propios hijos."""
    pago = get_object_or_404(
        Pago.objects.select_related('pension__alumno__padre', 'pension__anio_academico'),
        id=pago_id,
    )
    if request.user.es_padre and pago.pension.alumno.padre_id != request.user.id:
        raise Http404('Recibo no encontrado.')

    pdf_bytes, filename = generar_recibo_pdf_bytes(pago)
    disposition = 'attachment' if request.GET.get('descargar') == '1' else 'inline'
    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'{disposition}; filename="{filename}"'
    return response


def _construir_familias_data(anio_id, hoy):
    """Construye la estructura serializable de Padres -> Hijos -> Pensiones."""
    padres_qs = Usuario.objects.filter(es_padre=True).prefetch_related(
        Prefetch(
            'alumnos',
            queryset=Alumno.objects.order_by('apellidos', 'nombres').prefetch_related(
                Prefetch(
                    'pensiones',
                    queryset=PensionMensual.objects.select_related('anio_academico', 'pago')
                    .order_by('-anio_academico__anio', 'mes'),
                )
            ),
        )
    ).order_by('last_name', 'first_name', 'username')

    familias_data = []
    for padre in padres_qs:
        hijos_list = []
        deuda_familiar = 0
        pagado_familiar = 0
        pendientes_familiar = 0
        pagados_familiar = 0

        for alumno in padre.alumnos.all():
            pensiones_list = []
            pendientes_hijo = 0
            pagados_hijo = 0
            deuda_hijo = 0
            pagado_hijo = 0

            for p in alumno.pensiones.all():
                if anio_id and p.anio_academico_id != anio_id:
                    continue
                tiene_pago = p.pagado and hasattr(p, 'pago')
                if p.pagado:
                    pagados_hijo += 1
                    pagado_hijo += float(p.pago.monto_pagado if tiene_pago else p.monto_deuda)
                else:
                    pendientes_hijo += 1
                    deuda_hijo += float(p.monto_deuda)

                pensiones_list.append({
                    'id': p.id,
                    'anio_id': p.anio_academico_id,
                    'anio': p.anio_academico.anio,
                    'mes_num': p.mes,
                    'mes': p.get_mes_display(),
                    'monto': f"{p.monto_deuda:.2f}",
                    'vencimiento': p.fecha_vencimiento.strftime('%d/%m/%Y'),
                    'vencida': bool(not p.pagado and p.fecha_vencimiento < hoy),
                    'pagado': p.pagado,
                    'pago': {
                        'id': p.pago.id,
                        'monto': f"{p.pago.monto_pagado:.2f}",
                        'metodo': p.pago.get_metodo_pago_display(),
                        'numero_operacion': p.pago.numero_operacion or '—',
                        'fecha': p.pago.fecha_registro.strftime('%d/%m/%Y %H:%M'),
                        'comprobante_url': p.pago.comprobante.url if p.pago.comprobante else '',
                        'recibo_url': reverse('descargar_recibo_pdf', args=[p.pago.id]),
                    } if tiene_pago else None,
                })

            pendientes_familiar += pendientes_hijo
            pagados_familiar += pagados_hijo
            deuda_familiar += deuda_hijo
            pagado_familiar += pagado_hijo

            hijos_list.append({
                'id': alumno.id,
                'nombres': alumno.nombres,
                'apellidos': alumno.apellidos,
                'nombre_completo': f"{alumno.apellidos}, {alumno.nombres}",
                'grado': alumno.grado,
                'activo': alumno.activo,
                'pendientes_count': pendientes_hijo,
                'pagados_count': pagados_hijo,
                'total_cuotas': pendientes_hijo + pagados_hijo,
                'deuda_total': f"{deuda_hijo:.2f}",
                'pagado_total': f"{pagado_hijo:.2f}",
                'pensiones': pensiones_list,
            })

        nombre_padre = f"{padre.first_name} {padre.last_name}".strip() or padre.username
        familias_data.append({
            'id': padre.id,
            'dni': padre.username,
            'nombres': padre.first_name or '',
            'apellidos': padre.last_name or '',
            'nombre_completo': nombre_padre,
            'telefono': padre.telefono or 'Sin celular',
            'email': padre.email or 'Sin correo',
            'pendientes_count': pendientes_familiar,
            'pagados_count': pagados_familiar,
            'deuda_total': f"{deuda_familiar:.2f}",
            'pagado_total': f"{pagado_familiar:.2f}",
            'hijos': hijos_list,
        })
    return familias_data


@login_required
@user_passes_test(is_admin)
def expedientes_pago(request):
    """Apartado de Expedientes de Pago:
    - Busca por DNI/nombre del padre o del estudiante.
    - Muestra a la izquierda los datos del padre y el listado de sus hijos.
    - Muestra a la derecha el expediente detallado de pagos del hijo seleccionado."""
    hoy = timezone.now().date()
    anio_id, anios = anio_filtrado(request)
    familias_data = _construir_familias_data(anio_id, hoy)

    initial_padre_id = request.GET.get('padre')
    initial_alumno_id = request.GET.get('alumno')

    if anio_id:
        anio_label = f"Año {AnioAcademico.objects.get(id=anio_id).anio}"
    else:
        anio_label = 'Todos los años'

    context = {
        'familias_data': familias_data,
        'anios': anios,
        'anio_seleccionado': anio_id,
        'anio_label': anio_label,
        'initial_padre_id': int(initial_padre_id) if str(initial_padre_id).isdigit() else None,
        'initial_alumno_id': int(initial_alumno_id) if str(initial_alumno_id).isdigit() else None,
    }
    return render(request, 'administrador/pagos_expedientes.html', context)


@login_required
@user_passes_test(is_admin)
def deudores(request):
    """Listado de alumnos con cuotas impagas (morosos) del año seleccionado.

    Solo lectura: agrupa las pensiones no pagadas por alumno y muestra cuántas
    cuotas debe y el monto total, ordenado de mayor a menor deuda."""
    anio_id, anios = anio_filtrado(request)

    pendientes = PensionMensual.objects.filter(pagado=False)
    if anio_id:
        pendientes = pendientes.filter(anio_academico_id=anio_id)

    filas = (pendientes
             .values('alumno')
             .annotate(n_cuotas=Count('id'), total=Sum('monto_deuda'))
             .order_by('-total'))

    alumnos = {
        a.id: a
        for a in Alumno.objects.filter(id__in=[f['alumno'] for f in filas]).select_related('padre')
    }
    deudas = [
        {'alumno': alumnos[f['alumno']], 'n_cuotas': f['n_cuotas'], 'total': f['total']}
        for f in filas if f['alumno'] in alumnos
    ]

    if anio_id:
        anio_label = f"Año {AnioAcademico.objects.get(id=anio_id).anio}"
    else:
        anio_label = 'Todos los años'

    context = {
        'deudas': deudas,
        'anios': anios,
        'anio_seleccionado': anio_id,
        'anio_label': anio_label,
        'total_alumnos_deuda': len(deudas),
        'total_general': sum((d['total'] for d in deudas), 0),
    }
    return render(request, 'administrador/pagos_deudores.html', context)


@login_required
@user_passes_test(is_admin)
def enviar_notificacion(request):
    """Envía notificaciones a los padres/apoderados."""
    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            destinatarios = data.get('destinatarios', 'todos')  # 'todos' o 'seleccionados'
            padres_ids = data.get('padres_ids', [])
            titulo = data.get('titulo', '').strip()
            mensaje = data.get('mensaje', '').strip()

            # Modo personalizado: una notificación distinta por apoderado (usado desde la
            # página de Deudores para recordarle a cada familia su monto exacto de deuda).
            personalizados = data.get('personalizados')
            if personalizados:
                if not titulo:
                    return JsonResponse({'success': False, 'error': 'El título es obligatorio.'})
                creadas = 0
                for item in personalizados:
                    mensaje_item = (item.get('mensaje') or '').strip()
                    padre = Usuario.objects.filter(id=item.get('padre_id'), es_padre=True).first()
                    if padre and mensaje_item:
                        Notificacion.objects.create(padre=padre, titulo=titulo, mensaje=mensaje_item)
                        creadas += 1
                if creadas == 0:
                    return JsonResponse({'success': False, 'error': 'No se envió ninguna notificación.'})
                return JsonResponse({'success': True, 'mensaje': f'Se enviaron {creadas} notificación(es).'})

            # Modo personalizado: una notificación distinta por apoderado (usado desde la
            # página de Deudores para recordarle a cada familia su monto exacto de deuda).
            personalizados = data.get('personalizados')
            if personalizados:
                if not titulo:
                    return JsonResponse({'success': False, 'error': 'El título es obligatorio.'})
                anio_obj = AnioAcademico.objects.order_by('-anio').first()
                anio = anio_obj.anio if anio_obj else timezone.now().year
                creadas = 0
                for item in personalizados:
                    mensaje_item = (item.get('mensaje') or '').strip()
                    padre = Usuario.objects.filter(id=item.get('padre_id'), es_padre=True).first()
                    if padre and mensaje_item:
                        Notificacion.objects.create(padre=padre, titulo=titulo, mensaje=mensaje_item)
                        try:
                            pendientes = PensionMensual.objects.filter(
                                alumno__padre=padre, pagado=False
                            )
                            if anio_obj:
                                pendientes = pendientes.filter(anio_academico=anio_obj)
                            n_cuotas = pendientes.count()
                            monto_total = pendientes.aggregate(total=Sum('monto_deuda'))['total'] or 0
                            alumno = Alumno.objects.filter(padre=padre).first()
                        except Exception:
                            n_cuotas = 0
                            monto_total = 0
                            alumno = None
                        transaction.on_commit(lambda p=padre, a=alumno, n=n_cuotas, m=monto_total,
                                              y=anio, msg=mensaje_item: emitir_evento(
                            "recordatorio.moroso",
                            {
                                "padre": {"id": p.id,
                                          "nombre": f"{p.first_name} {p.last_name}".strip(),
                                          "telefono": p.telefono or "",
                                          "telegram_chat_id": p.telegram_chat_id or ""},
                                "alumno": {
                                    "id": a.id if a else 0,
                                    "nombre": f"{a.nombres} {a.apellidos}".strip() if a else "",
                                    "grado": a.grado if a else "",
                                },
                                "cuotas_pendientes": n,
                                "monto_total": f"{m:.2f}",
                                "anio": y,
                                "mensaje": msg,
                            },
                            idempotency_key=f"recordatorio:{y}:padre:{p.id}:{n}",
                        ))
                        creadas += 1
                if creadas == 0:
                    return JsonResponse({'success': False, 'error': 'No se envió ninguna notificación.'})
                return JsonResponse({'success': True, 'mensaje': f'Se enviaron {creadas} notificación(es).'})

            if not titulo or not mensaje:
                return JsonResponse({'success': False, 'error': 'Título y mensaje son obligatorios.'})
            
            # Determinar destinatarios
            if destinatarios == 'todos':
                padres = Usuario.objects.filter(es_padre=True)
            else:
                padres = Usuario.objects.filter(id__in=padres_ids, es_padre=True)
            
            if not padres.exists():
                return JsonResponse({'success': False, 'error': 'No hay destinatarios válidos.'})
            
            # Crear notificaciones y disparar recordatorio hacia n8n (fail-safe)
            notificaciones_creadas = 0
            for padre in padres:
                Notificacion.objects.create(
                    padre=padre,
                    titulo=titulo,
                    mensaje=mensaje
                )
                notificaciones_creadas += 1
                _disparar_recordatorio_n8n(padre, mensaje, titulo)

            return JsonResponse({
                'success': True,
                'mensaje': f'Se enviaron {notificaciones_creadas} notificación(es).'
            })
        except json.JSONDecodeError:
            return JsonResponse({'success': False, 'error': 'Datos inválidos.'})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)})
    
    # GET: devolver lista de padres para el modal
    if request.method == 'GET':
        padres = Usuario.objects.filter(es_padre=True).values('id', 'username', 'first_name', 'last_name', 'telefono')
        return JsonResponse({'padres': list(padres)})
    
    return JsonResponse({'success': False, 'error': 'Método no permitido.'})


def _disparar_recordatorio_n8n(padre, mensaje, titulo):
    """Dispara evento `recordatorio.moroso` hacia n8n por un padre (fail-safe).

    Cualquier error de consulta o de red se captura: la app nunca se rompe
    si n8n está apagado o `N8N_ENABLED` es False.
    """
    try:
        anio_obj = AnioAcademico.objects.order_by('-anio').first()
        anio = anio_obj.anio if anio_obj else timezone.now().year
        pendientes = PensionMensual.objects.filter(alumno__padre=padre, pagado=False)
        if anio_obj:
            pendientes = pendientes.filter(anio_academico=anio_obj)
        n_cuotas = pendientes.count()
        monto_total = pendientes.aggregate(total=Sum('monto_deuda'))['total'] or 0
        alumno = Alumno.objects.filter(padre=padre).first()
    except Exception:
        anio = timezone.now().year
        n_cuotas = 0
        monto_total = 0
        alumno = None
    transaction.on_commit(lambda p=padre, a=alumno, n=n_cuotas, m=monto_total,
                          y=anio, msg=mensaje, t=titulo: emitir_evento(
        "recordatorio.moroso",
        {
            "padre": {"id": p.id,
                      "nombre": f"{p.first_name} {p.last_name}".strip(),
                      "telefono": p.telefono or "",
                      "telegram_chat_id": p.telegram_chat_id or ""},
            "alumno": {
                "id": a.id if a else 0,
                "nombre": f"{a.nombres} {a.apellidos}".strip() if a else "",
                "grado": a.grado if a else "",
            },
            "cuotas_pendientes": n,
            "monto_total": f"{m:.2f}",
            "anio": y,
            "mensaje": msg,
        },
        idempotency_key=f"recordatorio:{y}:padre:{p.id}:{n}:{t[:30]}",
    ))
