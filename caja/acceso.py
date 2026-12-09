"""Ingreso de operadores con clave o PIN, cambio de operador, salida y cambio de clave."""
import re
import time

from django import forms
from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.db.models import F
from django.middleware.csrf import rotate_token
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.http import HttpResponse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .middleware import (CLAVE_ACTIVIDAD, CLAVE_OPERADOR, CLAVE_PUNTO, CLAVE_VERSION, MENSAJES_SALIDA,
                         cargar_contexto, cerrar_operador)
from .models import Operador, PuntoEmision
from .permisos import CredencialBloqueada, auditar, inicio_para, ip_de, verificar_credencial

PINES_DEBILES = {'0000', '1111', '1234', '12345', '123456', '4321', '654321', '000000', '111111', '2580', '1212'}


def validar_clave(clave, usuario=''):
    if len(clave) < 8:
        raise forms.ValidationError('La clave debe tener al menos 8 caracteres.')
    if clave.isdigit():
        raise forms.ValidationError('La clave no puede ser solo números. Para un código numérico usa el PIN.')
    if usuario and usuario.lower() in clave.lower():
        raise forms.ValidationError('La clave no puede contener el nombre de usuario.')
    return clave


def validar_pin(pin):
    if not re.fullmatch(r'\d{4,6}', pin):
        raise forms.ValidationError('El PIN debe tener entre 4 y 6 dígitos.')
    if pin in PINES_DEBILES or len(set(pin)) == 1:
        raise forms.ValidationError('Ese PIN es demasiado fácil de adivinar. Elige otro.')
    return pin


def puntos_activos():
    return PuntoEmision.objects.filter(activo=True, local__activo=True, local__empresa__isnull=False).select_related(
        'local__empresa').order_by('local__empresa', 'local__codigo', 'codigo')


class FormularioIngreso(forms.Form):
    punto = forms.ModelChoiceField(queryset=PuntoEmision.objects.none(), label='Punto de emisión', empty_label=None)
    usuario = forms.CharField(max_length=50, label='Usuario', widget=forms.TextInput(attrs={
        'autocomplete': 'username', 'autocapitalize': 'none', 'spellcheck': 'false', 'autofocus': True}))
    clave = forms.CharField(max_length=128, label='Clave o PIN', strip=False,
                            widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['punto'].queryset = puntos_activos()
        if settings.HELADERIA_CAJA_SRI_PRUEBAS:
            self.fields['punto'].label_from_instance = lambda punto: f'{punto} · Pruebas SRI'


class FormularioClave(forms.Form):
    actual = forms.CharField(label='Clave o PIN actual', max_length=128, strip=False,
                             widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}))
    nueva = forms.CharField(label='Nueva clave', max_length=128, strip=False, required=False,
                            help_text='Al menos 8 caracteres, sin el nombre de usuario. Déjala vacía para conservarla.',
                            widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}))
    confirmar = forms.CharField(label='Repite la nueva clave', max_length=128, strip=False, required=False,
                                widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}))
    pin = forms.CharField(label='Nuevo PIN (opcional)', max_length=6, required=False,
                          help_text='4 a 6 dígitos para cambiar de operador o autorizar acciones rápidamente.',
                          widget=forms.PasswordInput(attrs={'inputmode': 'numeric', 'autocomplete': 'new-password'}))

    def __init__(self, *args, operador, inicial=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.operador = operador
        self.inicial = inicial
        if inicial:
            del self.fields['actual']
        if inicial or operador.debe_cambiar_clave or not operador.clave_hash:
            self.fields['nueva'].required = True
            self.fields['nueva'].help_text = 'Al menos 8 caracteres, sin el nombre de usuario.'
            self.fields['confirmar'].required = True

    def clean_nueva(self):
        nueva = self.cleaned_data['nueva']
        return validar_clave(nueva, self.operador.usuario) if nueva else nueva

    def clean_pin(self):
        pin = self.cleaned_data['pin']
        return validar_pin(pin) if pin else pin

    def clean(self):
        datos = super().clean()
        nueva = datos.get('nueva')
        if nueva and nueva != datos.get('confirmar'):
            self.add_error('confirmar', 'Las claves no coinciden.')
        if not self.inicial and nueva and self.operador.clave_hash and check_password(nueva, self.operador.clave_hash):
            self.add_error('nueva', 'La nueva clave debe ser distinta de la actual.')
        if not self.inicial and not self.errors and not (nueva or datos.get('pin')):
            raise forms.ValidationError('Ingresa una nueva clave o un nuevo PIN.')
        return datos


def requiere_configuracion_inicial():
    """Verdadero mientras ningún administrador activo tenga clave: el primero la define en el ingreso."""
    return not Operador.objects.filter(activo=True, rol=Operador.Rol.ADMIN).exclude(clave_hash='', pin_hash='').exists()


def administrador_inicial():
    return Operador.objects.filter(activo=True, rol=Operador.Rol.ADMIN).order_by('pk').first()


def iniciar_sesion(request, operador, punto):
    request.session.cycle_key()
    rotate_token(request)
    request.session[CLAVE_OPERADOR] = operador.pk
    request.session[CLAVE_PUNTO] = punto.pk
    request.session[CLAVE_VERSION] = operador.version_sesion
    request.session[CLAVE_ACTIVIDAD] = int(time.time())
    Operador.objects.filter(pk=operador.pk).update(ultimo_acceso=timezone.now())
    auditar('acceso.ingreso', f'{operador.usuario} ingresó en {punto}.', operador=operador, punto=punto, ip=ip_de(request))


def destino_seguro(request, operador):
    siguiente = request.POST.get('siguiente') or request.GET.get('siguiente') or ''
    if siguiente and url_has_allowed_host_and_scheme(siguiente, {request.get_host()}, require_https=request.is_secure()) \
            and not siguiente.startswith(('/ingresar/', '/salir/')):
        return siguiente
    return inicio_para(operador)


@never_cache
@require_http_methods(['GET', 'POST'])
def ingresar(request):
    if requiere_configuracion_inicial():
        if not settings.HELADERIA_CONFIGURACION_INICIAL_WEB:
            return render(request, 'ingresar.html', {'configuracion_pendiente': True}, status=503)
        return configuracion_inicial(request)
    ctx, _ = cargar_contexto(request)
    if ctx is not None and request.method == 'GET':
        return redirect(inicio_para(ctx.operador))
    punto_previo = request.session.get(CLAVE_PUNTO)
    formulario = FormularioIngreso(request.POST or None, initial={'punto': punto_previo})
    error = ''
    if request.method == 'POST' and formulario.is_valid():
        datos = formulario.cleaned_data
        punto = datos['punto']
        operador = Operador.objects.filter(usuario=datos['usuario'].strip(), activo=True).first()
        try:
            if operador is not None and not operador.tiene_credencial:
                error = 'Este usuario aún no tiene clave. Pide a Administración que se la asigne.'
            elif operador is None or not verificar_credencial(operador, datos['clave'], punto=punto, ip=ip_de(request)):
                error = 'Usuario, clave o PIN incorrectos.'
            elif not operador.puede_trabajar_en(punto):
                error = f'{operador.nombre} no puede trabajar en {punto}. Elige otro punto de emisión.'
            else:
                iniciar_sesion(request, operador, punto)
                if operador.debe_cambiar_clave:
                    return redirect('cambiar_clave')
                return redirect(destino_seguro(request, operador))
        except CredencialBloqueada as exc:
            error = str(exc)
    return render(request, 'ingresar.html', {
        'form': formulario, 'error': error, 'aviso': MENSAJES_SALIDA.get(request.GET.get('motivo'), ''),
        'siguiente': request.POST.get('siguiente') or request.GET.get('siguiente', ''),
    }, status=400 if error else 200)


@transaction.atomic
def guardar_credenciales(operador, datos, request, accion):
    campos = ['debe_cambiar_clave', 'version_sesion']
    if datos.get('nueva'):
        operador.clave_hash = make_password(datos['nueva'])
        campos.append('clave_hash')
    if datos.get('pin'):
        operador.pin_hash = make_password(datos['pin'])
        campos.append('pin_hash')
    operador.debe_cambiar_clave = False
    operador.version_sesion = F('version_sesion') + 1
    operador.save(update_fields=campos)
    operador.refresh_from_db(fields=['version_sesion'])
    cambios = [nombre for nombre, valor in (('clave', datos.get('nueva')), ('PIN', datos.get('pin'))) if valor]
    auditar(accion, f'{operador.usuario} actualizó su {" y ".join(cambios)}.', operador=operador, ip=ip_de(request))


def configuracion_inicial(request):
    """Primer arranque: el administrador inicial define su clave antes de que nadie pueda ingresar."""
    operador = administrador_inicial()
    if operador is None:
        return render(request, 'ingresar.html', {'sin_administrador': True}, status=503)
    formulario = FormularioClave(request.POST or None, operador=operador, inicial=True)
    if request.method == 'POST' and formulario.is_valid():
        punto_id = request.POST.get('punto', '')
        punto = puntos_activos().filter(pk=punto_id).first() if punto_id.isdecimal() else None
        if punto is None or not operador.puede_trabajar_en(punto):
            formulario.add_error(None, 'Elige un punto de emisión válido para el administrador.')
        elif requiere_configuracion_inicial():
            guardar_credenciales(operador, formulario.cleaned_data, request, 'acceso.configuracion_inicial')
            iniciar_sesion(request, operador, punto)
            return redirect(inicio_para(operador))
    return render(request, 'ingresar.html', {'inicial': True, 'form': formulario, 'operador': operador,
                                             'puntos': puntos_activos()})


@require_POST
def salir(request):
    ctx = request.ctx
    motivo = request.POST.get('motivo')
    if ctx is not None:
        textos = {'cambiar': 'cambió de operador', 'inactividad': 'salió por inactividad'}
        auditar('acceso.inactividad' if motivo == 'inactividad' else 'acceso.salida',
                f'{ctx.operador.usuario} {textos.get(motivo, "cerró sesión")}.', ctx)
    if motivo == 'salir':
        request.session.flush()
    else:
        cerrar_operador(request)
    return redirect('ingresar' if motivo != 'inactividad' else '/ingresar/?motivo=inactividad')


@never_cache
@require_http_methods(['GET', 'POST'])
def cambiar_clave(request):
    ctx = request.ctx
    operador = ctx.operador
    formulario = FormularioClave(request.POST or None, operador=operador)
    if request.method == 'POST' and formulario.is_valid():
        try:
            valida = verificar_credencial(operador, formulario.cleaned_data['actual'], punto=ctx.punto, ip=ctx.ip, motivo='cambio de clave')
        except CredencialBloqueada as exc:
            cerrar_operador(request)
            return render(request, 'ingresar.html', {'form': FormularioIngreso(initial={'punto': ctx.punto.pk}),
                                                     'error': str(exc)}, status=403)
        if not valida:
            formulario.add_error('actual', 'La clave o el PIN actual no es correcto.')
        else:
            guardar_credenciales(operador, formulario.cleaned_data, request, 'acceso.clave')
            request.session[CLAVE_VERSION] = operador.version_sesion
            return redirect(inicio_para(operador))
    return render(request, 'clave.html', {'ctx': ctx, 'form': formulario, 'obligatorio': operador.debe_cambiar_clave})


@never_cache
@require_GET
def pulso_sesion(request):
    """La pantalla avisa que el operador sigue trabajando aunque no haya enviado datos (por ejemplo, al armar un pedido)."""
    return HttpResponse(status=204)
