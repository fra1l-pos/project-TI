import datetime
import json
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings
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


@override_settings(
    MERCADOPAGO_PUBLIC_KEY='TEST-pub-key',
    MERCADOPAGO_ACCESS_TOKEN='TEST-access-token',
)
class MercadoPagoPadreTests(TestCase):
    def setUp(self):
        self.padre = Usuario.objects.create_user(
            username='71234567',
            password='71234567',
            first_name='María',
            last_name='Castro',
            email='maria@ejemplo.com',
            es_padre=True,
        )
        self.alumno = Alumno.objects.create(
            padre=self.padre,
            nombres='Mateo',
            apellidos='Ramos Castro',
            grado='1ro Secundaria B',
            mes_ingreso=3,
            activo=True,
        )
        self.anio = AnioAcademico.objects.create(anio=2026, pension_base=Decimal('350.00'))
        self.pension = PensionMensual.objects.create(
            alumno=self.alumno,
            anio_academico=self.anio,
            mes=4,
            monto_deuda=Decimal('350.00'),
            fecha_vencimiento=datetime.date(2026, 4, 28),
            pagado=False,
        )

    @patch('pagos.views.padre.crear_pago_yape')
    def test_pagar_yape_mp_aprobado_registra_pago(self, mock_yape):
        mock_yape.return_value = {
            'id': 'ORD01TEST',
            'status': 'processed',
            'status_detail': 'accredited',
            'transactions': {
                'payments': [
                    {
                        'id': 'PAY01TEST9988',
                        'status': 'processed',
                        'status_detail': 'accredited',
                    }
                ]
            },
        }
        self.client.force_login(self.padre)
        resp = self.client.post(
            reverse('pagar_yape_mp', args=[self.pension.id]),
            data=json.dumps({'token': 'yape-tok-123', 'phone': '111111111', 'email': 'maria@ejemplo.com'}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['ok'])
        self.pension.refresh_from_db()
        self.assertTrue(self.pension.pagado)
        pago = Pago.objects.get(pension=self.pension)
        self.assertEqual(pago.metodo_pago, 'YAPE_PLIN')
        self.assertEqual(pago.numero_operacion, 'MP-YAPE-PAY01TEST9988')
        self.assertTrue(Notificacion.objects.filter(padre=self.padre).exists())

    @patch('pagos.views.padre.crear_pago_yape')
    def test_pagar_yape_mp_rechazado_mantiene_pendiente(self, mock_yape):
        mock_yape.return_value = {
            'id': 'ORD02TEST',
            'status': 'failed',
            'status_detail': 'insufficient_amount',
            'transactions': {
                'payments': [
                    {
                        'id': 'PAY02TEST',
                        'status': 'failed',
                        'status_detail': 'insufficient_amount',
                    }
                ]
            },
        }
        self.client.force_login(self.padre)
        resp = self.client.post(
            reverse('pagar_yape_mp', args=[self.pension.id]),
            data=json.dumps({'token': 'yape-tok-bad', 'phone': '111111113', 'email': 'maria@ejemplo.com'}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(resp.json()['ok'])
        self.assertIn('Fondos insuficientes', resp.json()['error'])
        self.pension.refresh_from_db()
        self.assertFalse(self.pension.pagado)

    @patch('pagos.views.padre.crear_preferencia_checkout_pro')
    def test_iniciar_checkout_pro_redirige_a_mercadopago(self, mock_pref):
        mock_pref.return_value = {
            'id': 'pref-123',
            'init_point': 'https://www.mercadopago.com.pe/checkout/v1/redirect?pref_id=pref-123',
        }
        self.client.force_login(self.padre)
        resp = self.client.post(reverse('iniciar_checkout_pro', args=[self.pension.id]))
        self.assertEqual(resp.status_code, 302)
        self.assertIn('mercadopago.com.pe/checkout', resp['Location'])

    @patch('pagos.views.padre.consultar_pago')
    def test_mercadopago_retorno_verifica_y_registra_pago(self, mock_consultar):
        mock_consultar.return_value = {
            'id': 55443322,
            'status': 'approved',
            'status_detail': 'accredited',
            'transaction_amount': 350.0,
            'external_reference': f'pension-{self.pension.id}',
            'payment_method_id': 'visa',
            'payment_type_id': 'credit_card',
        }
        self.client.force_login(self.padre)
        resp = self.client.get(reverse('mercadopago_retorno'), {'payment_id': '55443322'})
        self.assertEqual(resp.status_code, 302)
        self.pension.refresh_from_db()
        self.assertTrue(self.pension.pagado)
        pago = Pago.objects.get(pension=self.pension)
        self.assertEqual(pago.metodo_pago, 'TARJETA')
        self.assertEqual(pago.numero_operacion, 'MP-55443322')


@override_settings(
    MERCADOPAGO_PUBLIC_KEY='TEST-pub-key',
    MERCADOPAGO_ACCESS_TOKEN='TEST-access-token',
)
class ReciboPdfYPasarelaAdminTests(TestCase):
    def setUp(self):
        self.admin = Usuario.objects.create_superuser(
            username='admin_pdf',
            email='admin@colegio.edu.pe',
            password='pass',
            es_padre=False,
        )
        self.padre = Usuario.objects.create_user(
            username='45892134',
            password='45892134',
            first_name='Juan Carlos',
            last_name='Mendoza',
            email='juan@ejemplo.com',
            es_padre=True,
        )
        self.otro_padre = Usuario.objects.create_user(
            username='99999999',
            password='99999999',
            first_name='Otro',
            last_name='Padre',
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
        self.pension_pagada = PensionMensual.objects.create(
            alumno=self.alumno,
            anio_academico=self.anio,
            mes=3,
            monto_deuda=Decimal('350.00'),
            fecha_vencimiento=datetime.date(2026, 3, 28),
            pagado=True,
        )
        self.pago = Pago.objects.create(
            pension=self.pension_pagada,
            monto_pagado=Decimal('350.00'),
            metodo_pago='YAPE_PLIN',
            numero_operacion='MP-YAPE-12345',
        )
        self.pension_pendiente = PensionMensual.objects.create(
            alumno=self.alumno,
            anio_academico=self.anio,
            mes=5,
            monto_deuda=Decimal('350.00'),
            fecha_vencimiento=datetime.date(2026, 5, 28),
            pagado=False,
        )

    def test_recibo_pdf_accesible_para_admin_y_padre_dueno_pero_no_terceros(self):
        url = reverse('descargar_recibo_pdf', args=[self.pago.id])

        # Admin descarga cualquier recibo
        self.client.force_login(self.admin)
        resp_admin = self.client.get(url)
        self.assertEqual(resp_admin.status_code, 200)
        self.assertEqual(resp_admin['Content-Type'], 'application/pdf')
        self.assertTrue(resp_admin.content.startswith(b'%PDF-'))

        # Padre dueño descarga su recibo
        self.client.force_login(self.padre)
        resp_padre = self.client.get(url)
        self.assertEqual(resp_padre.status_code, 200)
        self.assertTrue(resp_padre.content.startswith(b'%PDF-'))

        # Otro padre no puede acceder
        self.client.force_login(self.otro_padre)
        resp_otro = self.client.get(url)
        self.assertEqual(resp_otro.status_code, 404)

    @patch('pagos.views.administrativo.crear_pago_yape')
    def test_pagar_yape_admin_cobra_y_devuelve_recibo_url(self, mock_yape):
        mock_yape.return_value = {
            'id': 'ORD-ADM-1',
            'status': 'processed',
            'status_detail': 'accredited',
            'transactions': {
                'payments': [
                    {'id': 'PAY-ADM-1', 'status': 'processed', 'status_detail': 'accredited'}
                ]
            },
        }
        self.client.force_login(self.admin)
        resp = self.client.post(
            reverse('pagar_yape_admin', args=[self.pension_pendiente.id]),
            data=json.dumps({'token': 'tok-adm-1', 'phone': '111111111', 'email': 'juan@ejemplo.com'}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertTrue(payload['ok'])
        self.assertIn('/pagos/recibo/', payload['recibo_url'])
        self.pension_pendiente.refresh_from_db()
        self.assertTrue(self.pension_pendiente.pagado)

    @patch('pagos.views.administrativo.crear_preferencia_checkout_pro')
    def test_iniciar_checkout_pro_admin_redirige(self, mock_pref):
        mock_pref.return_value = {'init_point': 'https://www.mercadopago.com.pe/checkout/v1/redirect?pref_id=adm'}
        self.client.force_login(self.admin)
        resp = self.client.post(reverse('iniciar_checkout_pro_admin', args=[self.pension_pendiente.id]))
        self.assertEqual(resp.status_code, 302)
        self.assertIn('mercadopago.com.pe/checkout', resp['Location'])

    @patch('pagos.views.administrativo.consultar_pago')
    def test_mercadopago_retorno_admin_verifica_y_registra(self, mock_consultar):
        mock_consultar.return_value = {
            'id': 88776655,
            'status': 'approved',
            'status_detail': 'accredited',
            'transaction_amount': 350.0,
            'external_reference': f'pension-{self.pension_pendiente.id}',
            'payment_method_id': 'master',
            'payment_type_id': 'debit_card',
        }
        self.client.force_login(self.admin)
        resp = self.client.get(reverse('mercadopago_retorno_admin'), {'payment_id': '88776655'})
        self.assertEqual(resp.status_code, 302)
        self.pension_pendiente.refresh_from_db()
        self.assertTrue(self.pension_pendiente.pagado)
        pago = Pago.objects.get(pension=self.pension_pendiente)
        self.assertEqual(pago.metodo_pago, 'TARJETA')
        self.assertEqual(pago.numero_operacion, 'MP-88776655')
