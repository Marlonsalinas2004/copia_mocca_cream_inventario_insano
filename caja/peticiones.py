import json

from django.http import JsonResponse


def datos_json(request):
    datos = json.loads(request.body)
    if not isinstance(datos, dict):
        raise ValueError
    return datos


def error(mensaje, status=400):
    return JsonResponse({'error': mensaje}, status=status)
