"""Generador de Recibos / Comprobantes de Pago en PDF usando ReportLab."""
from io import BytesIO

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (
    HRFlowable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

COLOR_PRIMARIO = colors.HexColor('#14532D')    # colegio-900
COLOR_ACENTO = colors.HexColor('#16A34A')      # colegio-600
COLOR_FONDO_SUAVE = colors.HexColor('#F0FDF4') # colegio-50
COLOR_GRIS_CLARO = colors.HexColor('#F9FAFB')
COLOR_BORDE = colors.HexColor('#D1D5DB')
COLOR_TEXTO = colors.HexColor('#111827')
COLOR_MUTED = colors.HexColor('#6B7280')


def generar_recibo_pdf_bytes(pago):
    """Genera los bytes de un PDF limpio y profesional para un objeto Pago."""
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=2.0 * cm,
        leftMargin=2.0 * cm,
        topMargin=1.8 * cm,
        bottomMargin=1.8 * cm,
        title=f'Recibo de Pago N° {pago.id:06d}',
    )

    styles = getSampleStyleSheet()
    style_titulo_blanco = ParagraphStyle(
        'TituloBlanco',
        parent=styles['Heading1'],
        fontName='Helvetica-Bold',
        fontSize=16,
        leading=20,
        textColor=colors.white,
        spaceAfter=2,
    )
    style_subtitulo_blanco = ParagraphStyle(
        'SubtituloBlanco',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=9,
        leading=12,
        textColor=colors.HexColor('#DCFCE7'),
    )
    style_recibo_num = ParagraphStyle(
        'ReciboNum',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=11,
        leading=15,
        alignment=2,  # Right
        textColor=colors.white,
    )
    style_seccion = ParagraphStyle(
        'Seccion',
        parent=styles['Heading2'],
        fontName='Helvetica-Bold',
        fontSize=10,
        leading=14,
        textColor=COLOR_PRIMARIO,
        spaceBefore=12,
        spaceAfter=6,
    )
    style_label = ParagraphStyle(
        'Label',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=9,
        leading=12,
        textColor=COLOR_MUTED,
    )
    style_valor = ParagraphStyle(
        'Valor',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=9.5,
        leading=13,
        textColor=COLOR_TEXTO,
    )
    style_valor_bold = ParagraphStyle(
        'ValorBold',
        parent=style_valor,
        fontName='Helvetica-Bold',
    )
    style_pie = ParagraphStyle(
        'Pie',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=8,
        leading=11,
        alignment=1,  # Center
        textColor=COLOR_MUTED,
    )

    pension = pago.pension
    alumno = pension.alumno
    padre = alumno.padre
    fecha_local = timezone.localtime(pago.fecha_registro)
    numero_recibo = f'R-{pension.anio_academico.anio}-{pago.id:06d}'

    nombre_padre = f'{padre.first_name} {padre.last_name}'.strip() or padre.username
    nombre_alumno = f'{alumno.apellidos}, {alumno.nombres}'

    elementos = []

    # ── 1. Cabecera institucional ───────────────────────────────────
    header_table = Table(
        [
            [
                [
                    Paragraph('COLEGIO ITI — CHUPACA', style_titulo_blanco),
                    Paragraph('Sistema de Gestión de Pagos Escolares · Comprobante Oficial', style_subtitulo_blanco),
                ],
                [
                    Paragraph(f'RECIBO N° {numero_recibo}', style_recibo_num),
                    Paragraph(
                        f'Emitido: {fecha_local.strftime("%d/%m/%Y %H:%M")}',
                        ParagraphStyle(
                            'FechaRight',
                            parent=style_subtitulo_blanco,
                            alignment=2,
                        ),
                    ),
                ],
            ]
        ],
        colWidths=[11.0 * cm, 6.0 * cm],
    )
    header_table.setStyle(
        TableStyle(
            [
                ('BACKGROUND', (0, 0), (-1, -1), COLOR_PRIMARIO),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, -1), 14),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 14),
                ('LEFTPADDING', (0, 0), (0, 0), 14),
                ('RIGHTPADDING', (1, 0), (1, 0), 14),
                ('ROUNDEDCORNERS', [6, 6, 6, 6]),
            ]
        )
    )
    elementos.append(header_table)
    elementos.append(Spacer(1, 0.5 * cm))

    # ── 2. Datos del Estudiante y Apoderado ─────────────────────────
    elementos.append(Paragraph('1. DATOS DEL ESTUDIANTE Y APODERADO', style_seccion))

    info_table = Table(
        [
            [
                Paragraph('Estudiante:', style_label),
                Paragraph(nombre_alumno, style_valor_bold),
                Paragraph('Grado / Sección:', style_label),
                Paragraph(alumno.grado or '—', style_valor),
            ],
            [
                Paragraph('Padre / Apoderado:', style_label),
                Paragraph(nombre_padre, style_valor),
                Paragraph('DNI / Usuario:', style_label),
                Paragraph(padre.username, style_valor),
            ],
            [
                Paragraph('Teléfono:', style_label),
                Paragraph(padre.telefono or 'No registrado', style_valor),
                Paragraph('Correo:', style_label),
                Paragraph(padre.email or 'No registrado', style_valor),
            ],
        ],
        colWidths=[3.3 * cm, 5.7 * cm, 3.0 * cm, 5.0 * cm],
    )
    info_table.setStyle(
        TableStyle(
            [
                ('BACKGROUND', (0, 0), (-1, -1), COLOR_GRIS_CLARO),
                ('BOX', (0, 0), (-1, -1), 0.75, COLOR_BORDE),
                ('INNERGRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#E5E7EB')),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, -1), 7),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 7),
                ('LEFTPADDING', (0, 0), (-1, -1), 8),
                ('RIGHTPADDING', (0, 0), (-1, -1), 8),
            ]
        )
    )
    elementos.append(info_table)
    elementos.append(Spacer(1, 0.4 * cm))

    # ── 3. Detalle del Pago ─────────────────────────────────────────
    elementos.append(Paragraph('2. DETALLE DE LA OPERACIÓN', style_seccion))

    concepto = f'Pensión Escolar — {pension.get_mes_display()} {pension.anio_academico.anio}'
    detalle_table = Table(
        [
            [
                Paragraph('<b>Concepto</b>', ParagraphStyle('Th', parent=style_valor, textColor=colors.white, fontName='Helvetica-Bold')),
                Paragraph('<b>Vencimiento</b>', ParagraphStyle('Th', parent=style_valor, textColor=colors.white, fontName='Helvetica-Bold')),
                Paragraph('<b>Método de Pago</b>', ParagraphStyle('Th', parent=style_valor, textColor=colors.white, fontName='Helvetica-Bold')),
                Paragraph('<b>N° Operación</b>', ParagraphStyle('Th', parent=style_valor, textColor=colors.white, fontName='Helvetica-Bold')),
                Paragraph('<b>Importe</b>', ParagraphStyle('ThR', parent=style_valor, textColor=colors.white, fontName='Helvetica-Bold', alignment=2)),
            ],
            [
                Paragraph(concepto, style_valor_bold),
                Paragraph(pension.fecha_vencimiento.strftime('%d/%m/%Y'), style_valor),
                Paragraph(pago.get_metodo_pago_display(), style_valor),
                Paragraph(pago.numero_operacion or '—', style_valor),
                Paragraph(f'S/ {pago.monto_pagado:.2f}', ParagraphStyle('ValR', parent=style_valor_bold, alignment=2)),
            ],
        ],
        colWidths=[5.4 * cm, 2.5 * cm, 3.3 * cm, 3.3 * cm, 2.5 * cm],
    )
    detalle_table.setStyle(
        TableStyle(
            [
                ('BACKGROUND', (0, 0), (-1, 0), COLOR_ACENTO),
                ('BACKGROUND', (0, 1), (-1, 1), colors.white),
                ('BOX', (0, 0), (-1, -1), 0.75, COLOR_BORDE),
                ('INNERGRID', (0, 0), (-1, -1), 0.4, COLOR_BORDE),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, -1), 8),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
                ('LEFTPADDING', (0, 0), (-1, -1), 7),
                ('RIGHTPADDING', (0, 0), (-1, -1), 7),
            ]
        )
    )
    elementos.append(detalle_table)
    elementos.append(Spacer(1, 0.35 * cm))

    # ── 4. Cuadro Resumen de Total y Estado ─────────────────────────
    total_table = Table(
        [
            [
                Paragraph('ESTADO DEL PAGO: <font color="#15803D"><b>PAGADO / CANCELADO</b></font>', style_valor),
                Paragraph('TOTAL PAGADO:', ParagraphStyle('TotLbl', parent=style_label, alignment=2, fontSize=10)),
                Paragraph(
                    f'S/ {pago.monto_pagado:.2f}',
                    ParagraphStyle('TotVal', parent=style_valor_bold, alignment=2, fontSize=13, textColor=COLOR_PRIMARIO),
                ),
            ]
        ],
        colWidths=[9.5 * cm, 4.0 * cm, 3.5 * cm],
    )
    total_table.setStyle(
        TableStyle(
            [
                ('BACKGROUND', (0, 0), (-1, -1), COLOR_FONDO_SUAVE),
                ('BOX', (0, 0), (-1, -1), 1.0, COLOR_ACENTO),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, -1), 10),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
                ('LEFTPADDING', (0, 0), (-1, -1), 10),
                ('RIGHTPADDING', (0, 0), (-1, -1), 10),
            ]
        )
    )
    elementos.append(total_table)
    elementos.append(Spacer(1, 1.0 * cm))

    # ── 5. Pie de documento ─────────────────────────────────────────
    elementos.append(HRFlowable(width='100%', thickness=0.6, color=COLOR_BORDE))
    elementos.append(Spacer(1, 0.25 * cm))
    elementos.append(
        Paragraph(
            'Este comprobante acredita el registro del pago en el Portal de Pagos del Colegio ITI (Chupaca). '
            'Conserve este documento para cualquier consulta o trámite en secretaría administrativa.',
            style_pie,
        )
    )
    elementos.append(Spacer(1, 0.15 * cm))
    elementos.append(
        Paragraph(
            f'Código de verificación interna: {numero_recibo} · Ref. Operación: {pago.numero_operacion or "N/A"}',
            style_pie,
        )
    )

    doc.build(elementos)
    pdf_bytes = buffer.getvalue()
    buffer.close()
    return pdf_bytes, f'Recibo_{numero_recibo}_{alumno.apellidos.replace(" ", "_")}.pdf'
