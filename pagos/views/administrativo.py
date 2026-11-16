"""Vistas del panel administrativo (personal del colegio)."""
import datetime
import json

from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.http import JsonResponse
from django.db import IntegrityError, transaction
from django.db.models import Q, Count, Sum, Prefetch
from django.utils import timezone

from alumnos.models import Alumno
from usuarios.models import Usuario
from pagos.models import Pago, PensionMensual, AnioAcademico
from pagos.forms import AnioAcademicoForm, AdminPagoForm
from notificaciones.models import Notificacion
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
        'metodos_pago': Pago.METODOS_PAGO,
    }
    return render(request, 'administrador/pagos_registrar.html', context)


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
                        'monto': f"{p.pago.monto_pagado:.2f}",
                        'metodo': p.pago.get_metodo_pago_display(),
                        'numero_operacion': p.pago.numero_operacion or '—',
                        'fecha': p.pago.fecha_registro.strftime('%d/%m/%Y %H:%M'),
                        'comprobante_url': p.pago.comprobante.url if p.pago.comprobante else '',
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

            if not titulo or not mensaje:
                return JsonResponse({'success': False, 'error': 'Título y mensaje son obligatorios.'})
            
            # Determinar destinatarios
            if destinatarios == 'todos':
                padres = Usuario.objects.filter(es_padre=True)
            else:
                padres = Usuario.objects.filter(id__in=padres_ids, es_padre=True)
            
            if not padres.exists():
                return JsonResponse({'success': False, 'error': 'No hay destinatarios válidos.'})
            
            # Crear notificaciones
            notificaciones_creadas = 0
            for padre in padres:
                Notificacion.objects.create(
                    padre=padre,
                    titulo=titulo,
                    mensaje=mensaje
                )
                notificaciones_creadas += 1
            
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
