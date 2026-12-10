import re

from django.core import mail
from django.test import Client, TestCase, override_settings

from .apoyo_pruebas import CLAVE, ingresar, preparar_caja_prueba
from .models import Operador, RegistroAuditoria

NUEVA = 'cafe-con-helado-2026'


@override_settings(HELADERIA_CORREO_ACTIVO=True)
class RecuperacionClaveTest(TestCase):
    def setUp(self):
        preparar_caja_prueba()
        self.admin = Operador.objects.get(usuario='admin')
        Operador.objects.filter(pk=self.admin.pk).update(correo='duena@ejemplo.ec')

    def solicitar(self, usuario='admin', cliente=None):
        return (cliente or self.client).post('/recuperar/', {'usuario': usuario})

    def enlace(self):
        return re.search(r'https?://\S+', mail.outbox[-1].body).group(0)

    def test_enlace_por_correo_cambia_la_clave_una_sola_vez(self):
        sesion = Client()
        ingresar(sesion, 'admin')
        self.assertContains(self.solicitar(), 'te enviamos un enlace')
        self.assertEqual(mail.outbox[0].to, ['duena@ejemplo.ec'])
        enlace = self.enlace()
        self.assertContains(self.client.get(enlace), 'Crea una clave nueva')
        corta = self.client.post(enlace, {'nueva': 'corta', 'confirmar': 'corta'})
        self.assertContains(corta, 'al menos 8 caracteres')
        respuesta = self.client.post(enlace, {'nueva': NUEVA, 'confirmar': NUEVA})
        self.assertRedirects(respuesta, '/ingresar/?motivo=recuperada', fetch_redirect_response=False)
        self.assertTrue(RegistroAuditoria.objects.filter(accion='acceso.recuperacion', operador=self.admin).exists())
        # El enlace ya usado deja de servir y las sesiones abiertas se cierran.
        self.assertContains(self.client.get(enlace), 'ya no es válido', status_code=400)
        self.assertEqual(sesion.get('/').status_code, 302)
        ingreso = Client().post('/ingresar/', {'usuario': 'admin', 'clave': NUEVA, 'punto': 1})
        self.assertEqual(ingreso.status_code, 302)
        self.assertEqual(Client().post('/ingresar/', {'usuario': 'admin', 'clave': CLAVE, 'punto': 1}).status_code, 400)

    def test_misma_respuesta_si_el_usuario_no_existe_o_no_tiene_correo(self):
        for usuario in ('nadie', 'cajero-sin-correo'):
            self.assertContains(self.solicitar(usuario), 'te enviamos un enlace')
        self.assertEqual(mail.outbox, [])

    def test_limite_de_solicitudes_por_operador(self):
        for _ in range(5):
            self.solicitar(cliente=Client())
        self.assertEqual(len(mail.outbox), 3)

    def test_enlace_alterado_no_sirve(self):
        self.solicitar()
        self.assertContains(self.client.get(self.enlace()[:-3] + 'abc/'), 'ya no es válido', status_code=400)

    @override_settings(HELADERIA_CORREO_ACTIVO=False, DEBUG=False)
    def test_sin_correo_configurado_indica_pedir_clave_temporal(self):
        self.assertContains(self.client.get('/recuperar/'), 'aún no está configurada')
        self.solicitar()
        self.assertEqual(mail.outbox, [])
