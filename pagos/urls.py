from django.urls import path
from pagos.views import administrativo, padre, integraciones

urlpatterns = [
    # ── Administrativo ──────────────────────────────────────────
    path('', administrativo.admin_dashboard, name='admin_dashboard'),
    path('registrar/', administrativo.registrar_pago_admin, name='registrar_pago_admin'),
    path('admin/mercadopago/yape/<int:pension_id>/', administrativo.pagar_yape_admin, name='pagar_yape_admin'),
    path('admin/mercadopago/checkout/<int:pension_id>/', administrativo.iniciar_checkout_pro_admin, name='iniciar_checkout_pro_admin'),
    path('admin/mercadopago/retorno/', administrativo.mercadopago_retorno_admin, name='mercadopago_retorno_admin'),
    path('expedientes/', administrativo.expedientes_pago, name='expedientes_pago'),
    path('recibo/<int:pago_id>/', administrativo.descargar_recibo_pdf, name='descargar_recibo_pdf'),
    path('anio/crear/', administrativo.crear_anio, name='crear_anio'),
    path('pensiones/alumno/<int:alumno_id>/', administrativo.pensiones_alumno, name='pensiones_alumno'),
    path('deudores/', administrativo.deudores, name='deudores'),
    path('notificacion/enviar/', administrativo.enviar_notificacion, name='enviar_notificacion'),

    # ── Integración n8n (solo lectura y vinculación) ────────────
    path('integraciones/n8n/deudores/', integraciones.deudores_json, name='n8n_deudores'),
    path('integraciones/n8n/resumen/', integraciones.resumen_json, name='n8n_resumen'),
    path('integraciones/n8n/vincular-telegram/', integraciones.vincular_telegram, name='n8n_vincular_telegram'),

    # ── Portal del Padre / Apoderado ────────────────────────────
    path('mis-hijos/', padre.padre_dashboard, name='padre_dashboard'),
    path('pendientes/', padre.pendientes_pago, name='pendientes_pago'),
    path('pagar/<int:pension_id>/', padre.registrar_pago, name='registrar_pago'),
    path('mercadopago/yape/<int:pension_id>/', padre.pagar_yape_mp, name='pagar_yape_mp'),
    path('mercadopago/checkout/<int:pension_id>/', padre.iniciar_checkout_pro, name='iniciar_checkout_pro'),
    path('mercadopago/retorno/', padre.mercadopago_retorno, name='mercadopago_retorno'),
    path('notificaciones/', padre.notificaciones_lista, name='notificaciones_lista'),
    path('notificaciones/todas-leidas/', padre.marcar_todas_leidas, name='marcar_todas_leidas'),
    path('notificacion/leida/<int:notificacion_id>/', padre.marcar_notificacion_leida, name='marcar_leida_notificacion'),
]
