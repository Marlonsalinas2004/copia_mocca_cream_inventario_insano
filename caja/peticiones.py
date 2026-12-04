import json
import unicodedata

from django.http import JsonResponse


def datos_json(request):
    datos = json.loads(request.body)
    if not isinstance(datos, dict):
        raise ValueError
    return datos


def normalizar(texto):
    """Minúsculas y sin tildes: «Café» y «cafe» coinciden al buscar."""
    return ''.join(c for c in unicodedata.normalize('NFD', str(texto).casefold()) if unicodedata.category(c) != 'Mn')


def coincide(texto, busqueda):
    """Verdadero si el texto contiene todas las palabras buscadas."""
    texto = normalizar(texto)
    return all(termino in texto for termino in normalizar(busqueda).split())


def error(mensaje, status=400):
    return JsonResponse({'error': mensaje}, status=status)


def error_permiso(exc):
    """Respuesta JSON para acciones sin permiso. Si la acción admite autorización, la pantalla la pedirá."""
    from .permisos import AutorizacionInvalida, RequiereAutorizacion
    datos = {'error': str(exc)}
    if isinstance(exc, RequiereAutorizacion):
        datos['autorizacion'] = exc.permiso
    elif isinstance(exc, AutorizacionInvalida):
        datos['autorizacion'] = 'reintentar'
    return JsonResponse(datos, status=403)
