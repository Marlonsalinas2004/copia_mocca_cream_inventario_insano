import json
from io import BytesIO

from django.contrib.staticfiles import finders
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from PIL import Image

from .apoyo_pruebas import ingresar
from .fotos import foto_predeterminada
from .models import FotoProducto, Operador, Producto


class FotosProductoTest(TestCase):
    def test_todo_el_menu_inicial_tiene_fotos_estaticas(self):
        for producto in Producto.objects.filter(visible_en_menu=True):
            with self.subTest(codigo=producto.codigo):
                foto = foto_predeterminada(producto)
                self.assertTrue(foto)
                self.assertIsNotNone(finders.find(foto.removeprefix('/static/')))

    def test_administracion_puede_reemplazar_foto_sin_cambiar_precio_pendiente(self):
        ingresar(self.client, 'admin')
        producto = Producto.objects.get(codigo='MC-HELADO-SUAVE')
        # Simula un producto aún sin precio ni publicar (el menú final ya trae precio para el helado).
        Producto.objects.filter(pk=producto.pk).update(precio_centavos=0, activo=False)
        producto.refresh_from_db()
        editar = reverse('editar_producto', args=[producto.pk])
        foto_url = reverse('foto_producto', args=[producto.pk])
        datos = json.dumps({'nombre': producto.nombre, 'categoria': producto.categoria, 'precio': 0})

        def enviar(cliente, color):
            contenido = BytesIO()
            Image.new('RGB', (900, 600), color).save(contenido, format='PNG')
            archivo = SimpleUploadedFile('producto.png', contenido.getvalue(), content_type='image/png')
            return cliente.post(editar, {'producto': datos, 'foto': archivo})

        caja = Client()
        ingresar(caja, 'caja', Operador.Rol.CAJA)
        self.assertEqual(enviar(caja, 'red').status_code, 403)
        self.assertFalse(FotoProducto.objects.exists())

        respuesta = enviar(self.client, 'red')
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(respuesta.json()['foto'], foto_url)
        anterior = caja.get(foto_url)
        self.assertEqual(anterior['Content-Type'], 'image/jpeg')
        with Image.open(BytesIO(anterior.content)) as miniatura:
            self.assertEqual(miniatura.size, (192, 128))
        self.assertEqual(enviar(self.client, 'blue').status_code, 200)
        posterior = caja.get(foto_url)
        self.assertNotEqual(anterior.content, posterior.content)
        self.assertEqual(FotoProducto.objects.count(), 1)

        invalida = SimpleUploadedFile('invalida.png', b'contenido ajeno a una imagen', content_type='image/png')
        self.assertEqual(self.client.post(editar, {'producto': datos, 'foto': invalida}).status_code, 400)
        self.assertEqual(caja.get(foto_url).content, posterior.content)
        producto.refresh_from_db()
        self.assertEqual(producto.precio_centavos, 0)
        self.assertFalse(producto.activo)
