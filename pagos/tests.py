import datetime
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from alumnos.models import Alumno
from notificaciones.models import Notificacion
from pagos.models import AnioAcademico, Pago, PensionMensual
from usuarios.models import Usuario


class RegistrarPagoAdminTests(TestCase):
    def setUp(self):
        self.admin = Usuario.objects.create_superuser(
            username='admin_test',
            email='admin@test.com',
            password='pass',
            es_padre=False,
        )
        self.padre = Usuario.objects.create_user(
            username='45892134',
            password='45892134',
            first_name='Juan Carlos',
            last_name='Mendoza',
            telefono='987111222',
            es_padre=True,
        )
        self.alumno = Alumno.objects.create(
            padre=self.padre,
            nombres='Lucas',
            apellidos='Mendoza Quispe',
            grado='3ro Primaria A',
            mes_ingreso=3,
            activo=True,
        )
        self.anio = AnioAcademico.objects.create(anio=2026, pension_base=Decimal('350.00'))
        self.pension = PensionMensual.objects.create(
            alumno=self.alumno,
            anio_academico=self.anio,
            mes=3,
            monto_deuda=Decimal('350.00'),
            fecha_vencimiento=datetime.date(2026, 3, 28),
            pagado=False,
        )

    def test_get_registrar_pago_admin_incluye_familias_y_alumnos(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('registrar_pago_admin'))
        self.assertEqual(response.status_code, 200)
        familias = response.context['familias_data']
        self.assertEqual(len(familias), 1)
        self.assertEqual(familias[0]['dni'], '45892134')
        self.assertEqual(len(familias[0]['hijos']), 1)
        self.assertEqual(familias[0]['hijos'][0]['nombres'], 'Lucas')

    def test_get_expedientes_pago_admin(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('expedientes_pago'))
        self.assertEqual(response.status_code, 200)
        familias = response.context['familias_data']
        self.assertEqual(len(familias), 1)
        self.assertEqual(familias[0]['hijos'][0]['total_cuotas'], 1)

    def test_post_registrar_pago_admin_marca_pagado_y_notifica_al_padre(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse('registrar_pago_admin'),
            {
                'pension_id': self.pension.id,
                'monto_pagado': '350.00',
                'metodo_pago': 'EFECTIVO',
                'numero_operacion': 'REC-000999',
            },
        )
        self.assertEqual(response.status_code, 302)
        self.pension.refresh_from_db()
        self.assertTrue(self.pension.pagado)
        self.assertTrue(Pago.objects.filter(pension=self.pension, numero_operacion='REC-000999').exists())
        self.assertTrue(Notificacion.objects.filter(padre=self.padre).exists())
