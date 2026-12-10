"""Exige una sesión de operador válida en todas las pantallas salvo el ingreso y los archivos estáticos."""
import time
from urllib.parse import urlencode

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse

from .models import Operador, PuntoEmision
from .operaciones import Contexto
from .permisos import auditar, espera_json, ip_de

CLAVE_OPERADOR = 'operador_id'
CLAVE_PUNTO = 'punto_id'
CLAVE_VERSION = 'version_sesion'
CLAVE_ACTIVIDAD = 'ultima_actividad'
RUTAS_LIBRES = ('/ingresar/', '/recuperar/', '/static/', '/favicon.ico')
RUTAS_CAMBIO_CLAVE = ('/clave/', '/salir/')


def cerrar_operador(request):
    """Termina la sesión del operador pero recuerda el punto de emisión del equipo."""
    punto = request.session.get(CLAVE_PUNTO)
    request.session.flush()
    if punto:
        request.session[CLAVE_PUNTO] = punto


def cargar_contexto(request):
    """Devuelve (contexto, motivo). Si no hay contexto, el motivo explica por qué terminó la sesión."""
    sesion = request.session
    operador_id = sesion.get(CLAVE_OPERADOR)
    if not operador_id:
        return None, ''
    operador = Operador.objects.filter(pk=operador_id).select_related('empresa', 'local').first()
    punto = PuntoEmision.objects.filter(pk=sesion.get(CLAVE_PUNTO)).select_related('local__empresa').first()
    ip = ip_de(request)
    if operador is None or not operador.activo or sesion.get(CLAVE_VERSION) != operador.version_sesion:
        cerrar_operador(request)
        return None, 'revocada'
    if punto is None or not operador.puede_trabajar_en(punto):
        cerrar_operador(request)
        return None, 'punto'
    ahora = int(time.time())
    limite = settings.HELADERIA_INACTIVIDAD_MINUTOS * 60
    if limite and ahora - sesion.get(CLAVE_ACTIVIDAD, 0) > limite:
        auditar('acceso.inactividad', f'Sesión de {operador.usuario} cerrada por inactividad.', operador=operador, punto=punto, ip=ip)
        cerrar_operador(request)
        return None, 'inactividad'
    if ahora - sesion.get(CLAVE_ACTIVIDAD, 0) > 30:
        sesion[CLAVE_ACTIVIDAD] = ahora
    return Contexto(punto, operador, ip), ''


MENSAJES_SALIDA = {
    'inactividad': 'Tu sesión se cerró por inactividad.',
    'revocada': 'Tu sesión terminó porque cambiaron tus datos de acceso.',
    'punto': 'El punto de emisión ya no está disponible para tu usuario.',
    'recuperada': 'Tu clave se actualizó. Ingresa con la clave nueva.',
}


class SesionOperador:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.ctx = None
        if request.path.startswith(RUTAS_LIBRES):
            return self.get_response(request)
        ctx, motivo = cargar_contexto(request)
        if ctx is None:
            mensaje = MENSAJES_SALIDA.get(motivo, 'Inicia sesión para continuar.')
            if espera_json(request):
                return JsonResponse({'error': mensaje, 'sesion': motivo or 'requerida'}, status=401)
            parametros = {'siguiente': request.get_full_path()} if request.method == 'GET' else {}
            if motivo:
                parametros['motivo'] = motivo
            return redirect(reverse('ingresar') + ('?' + urlencode(parametros) if parametros else ''))
        request.ctx = ctx
        if ctx.operador.debe_cambiar_clave and request.path not in RUTAS_CAMBIO_CLAVE:
            if espera_json(request):
                return JsonResponse({'error': 'Cambia tu clave antes de continuar.', 'sesion': 'clave'}, status=401)
            return redirect('cambiar_clave')
        return self.get_response(request)
