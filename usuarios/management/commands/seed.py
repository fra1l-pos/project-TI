import datetime
from decimal import Decimal

from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand

from alumnos.models import Alumno
from notificaciones.models import Notificacion
from pagos.models import AnioAcademico, Pago, PensionMensual
from usuarios.models import Usuario


class Command(BaseCommand):
    help = (
        'Siembra datos demo completos: usuario administrativo, padres de familia, '
        'alumnos, año académico 2026, pensiones mensuales, pagos de ejemplo y notificaciones.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--reset',
            action='store_true',
            help='Elimina pagos, pensiones, alumnos y usuarios demo antes de volver a sembrar.',
        )

    def handle(self, *args, **options):
        if options['reset']:
            self.stdout.write(self.style.WARNING('Reiniciando datos demo...'))
            Pago.objects.all().delete()
            PensionMensual.objects.all().delete()
            Notificacion.objects.all().delete()
            Alumno.objects.all().delete()
            AnioAcademico.objects.all().delete()
            Usuario.objects.filter(
                username__in=['admin', 'administrativo', 'padre.ejemplo', '45892134', '71234567']
            ).delete()

        # ── 1. Usuarios Administrativos ──────────────────────────────
        admin_user, creado = Usuario.objects.get_or_create(
            username='admin',
            defaults={
                'email': 'admin@colegio.edu.pe',
                'first_name': 'Admin',
                'last_name': 'Principal',
                'es_padre': False,
                'is_staff': True,
                'is_superuser': True,
                'password': make_password('admin123'),
            },
        )
        if not creado:
            admin_user.es_padre = False
            admin_user.is_staff = True
            admin_user.is_superuser = True
            admin_user.set_password('admin123')
            admin_user.save()

        # ── 2. Año Académico 2026 ────────────────────────────────────
        anio_2026, _ = AnioAcademico.objects.get_or_create(
            anio=2026,
            defaults={'pension_base': Decimal('350.00')},
        )

        # ── 3. Padres / Apoderados y Alumnos Demo ────────────────────
        familias_demo = [
            {
                'username': 'padre.ejemplo',
                'password': 'padre123',
                'first_name': 'Juan',
                'last_name': 'Pérez',
                'email': 'juan.perez@ejemplo.com',
                'telefono': '987654321',
                'hijos': [
                    {
                        'nombres': 'Ana',
                        'apellidos': 'Pérez García',
                        'grado': '3ro Primaria A',
                        'mes_ingreso': 3,
                        'pagos_demo': [
                            (3, 'YAPE_PLIN', 'YP-90817263'),
                            (4, 'EFECTIVO', 'REC-000145'),
                        ],
                    },
                    {
                        'nombres': 'Luis',
                        'apellidos': 'Pérez García',
                        'grado': '1ro Secundaria B',
                        'mes_ingreso': 3,
                        'pagos_demo': [
                            (3, 'TRANSFERENCIA', 'OP-44556677'),
                        ],
                    },
                ],
            },
            {
                'username': '45892134',
                'password': '45892134',
                'first_name': 'Juan Carlos',
                'last_name': 'Mendoza Flores',
                'email': 'juan.mendoza@ejemplo.com',
                'telefono': '987111222',
                'hijos': [
                    {
                        'nombres': 'Lucas',
                        'apellidos': 'Mendoza Quispe',
                        'grado': '3ro Primaria A',
                        'mes_ingreso': 3,
                        'pagos_demo': [
                            (3, 'EFECTIVO', 'REC-000146'),
                            (4, 'YAPE_PLIN', 'YP-99283746'),
                        ],
                    },
                    {
                        'nombres': 'Sofía',
                        'apellidos': 'Mendoza Quispe',
                        'grado': '5to Primaria B',
                        'mes_ingreso': 3,
                        'pagos_demo': [],
                    },
                ],
            },
            {
                'username': '71234567',
                'password': '71234567',
                'first_name': 'María Elena',
                'last_name': 'Castro López',
                'email': 'maria.castro@ejemplo.com',
                'telefono': '912345678',
                'hijos': [
                    {
                        'nombres': 'Mateo',
                        'apellidos': 'Ramos Castro',
                        'grado': '1ro Secundaria B',
                        'mes_ingreso': 3,
                        'pagos_demo': [
                            (3, 'TRANSFERENCIA', 'BCP-8837465'),
                        ],
                    },
                ],
            },
        ]

        total_alumnos = 0
        total_pensiones = 0
        total_pagos = 0

        for fam in familias_demo:
            padre, p_creado = Usuario.objects.get_or_create(
                username=fam['username'],
                defaults={
                    'first_name': fam['first_name'],
                    'last_name': fam['last_name'],
                    'email': fam['email'],
                    'telefono': fam['telefono'],
                    'es_padre': True,
                    'password': make_password(fam['password']),
                },
            )
            if not p_creado:
                padre.first_name = fam['first_name']
                padre.last_name = fam['last_name']
                padre.telefono = fam['telefono']
                padre.es_padre = True
                padre.set_password(fam['password'])
                padre.save()

            for h in fam['hijos']:
                alumno, _ = Alumno.objects.get_or_create(
                    padre=padre,
                    nombres=h['nombres'],
                    apellidos=h['apellidos'],
                    defaults={
                        'grado': h['grado'],
                        'mes_ingreso': h['mes_ingreso'],
                        'activo': True,
                    },
                )
                total_alumnos += 1

                # Crear pensiones de Marzo a Diciembre para 2026
                pagos_map = {mes: (metodo, num_op) for mes, metodo, num_op in h['pagos_demo']}
                for mes in range(max(3, alumno.mes_ingreso), 13):
                    fecha_venc = datetime.date(anio_2026.anio, mes, 28)
                    pension, pen_creada = PensionMensual.objects.get_or_create(
                        alumno=alumno,
                        anio_academico=anio_2026,
                        mes=mes,
                        defaults={
                            'monto_deuda': anio_2026.pension_base,
                            'fecha_vencimiento': fecha_venc,
                            'pagado': False,
                        },
                    )
                    if pen_creada:
                        total_pensiones += 1

                    if mes in pagos_map and not hasattr(pension, 'pago'):
                        metodo, num_op = pagos_map[mes]
                        Pago.objects.create(
                            pension=pension,
                            monto_pagado=pension.monto_deuda,
                            metodo_pago=metodo,
                            numero_operacion=num_op,
                        )
                        pension.pagado = True
                        pension.save(update_fields=['pagado'])
                        total_pagos += 1

            # Crear notificación demo si no tiene ninguna
            if not Notificacion.objects.filter(padre=padre).exists():
                Notificacion.objects.create(
                    padre=padre,
                    titulo='Bienvenido al Portal de Pagos 2026',
                    mensaje=(
                        f'Estimado(a) {padre.first_name}, ya puede consultar el cronograma '
                        f'de pensiones del Año Escolar {anio_2026.anio} y registrar sus pagos.'
                    ),
                )

        self.stdout.write('')
        self.stdout.write(self.style.SUCCESS('═══ DATOS DEMO SEMBRADOS CORRECTAMENTE ═══'))
        self.stdout.write(self.style.SUCCESS('  • Administrativo : usuario "admin"          | clave "admin123"'))
        self.stdout.write(self.style.SUCCESS('  • Padre demo 1   : usuario "padre.ejemplo"  | clave "padre123" (2 hijos)'))
        self.stdout.write(self.style.SUCCESS('  • Padre demo 2   : usuario "45892134" (DNI) | clave "45892134" (2 hijos)'))
        self.stdout.write(self.style.SUCCESS('  • Padre demo 3   : usuario "71234567" (DNI) | clave "71234567" (1 hijo)'))
        self.stdout.write(
            f'  • Resumen        : {total_alumnos} alumnos procesados, '
            f'{total_pensiones} pensiones nuevas, {total_pagos} pagos demo creados.'
        )
