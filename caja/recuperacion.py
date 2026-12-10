"""Recuperación de la clave por correo: enlace de un solo uso que vence en 30 minutos."""
from datetime import timedelta

from django import forms
from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core import signing
from django.core.mail import send_mail
from django.db.models import F
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .acceso import validar_clave
from .models import Operador, RegistroAuditoria
from .permisos import auditar, ip_de

SAL = 'moccacream.recuperar-clave'
VIGENCIA = timedelta(minutes=30)
MAX_SOLICITUDES = 3  # por operador cada 30 minutos, para no inundar su correo
MAX_POR_SESION = 5
AVISO_ENVIADO = ('Si el usuario existe y tiene un correo registrado, te enviamos un enlace para crear una clave nueva. '
                 'Revisa tu bandeja de entrada y la carpeta de spam. El enlace vence en 30 minutos.')


def huella(operador):
    # Cambia al restablecer la clave o al revocar sesiones: el enlace sirve una sola vez.
    return salted_hmac(SAL, f'{operador.pk}:{operador.clave_hash}:{operador.version_sesion}').hexdigest()[:24]


def crear_token(operador):
    return signing.TimestampSigner(salt=SAL).sign(f'{operador.pk}:{huella(operador)}')


def operador_del_token(token):
    try:
        valor = signing.TimestampSigner(salt=SAL).unsign(token, max_age=VIGENCIA)
        pk, marca = valor.split(':')
    except (signing.BadSignature, ValueError):
        return None
    operador = Operador.objects.filter(pk=pk, activo=True).first() if pk.isdecimal() else None
    if operador is None or not constant_time_compare(marca, huella(operador)):
        return None
    return operador


class FormularioSolicitud(forms.Form):
    usuario = forms.CharField(label='Usuario', max_length=50,
                              widget=forms.TextInput(attrs={'autocomplete': 'username', 'autocapitalize': 'none', 'spellcheck': 'false'}))


class FormularioNuevaClave(forms.Form):
    nueva = forms.CharField(label='Nueva clave', max_length=128, strip=False,
                            help_text='Al menos 8 caracteres, sin el nombre de usuario.',
                            widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}))
    confirmar = forms.CharField(label='Repite la nueva clave', max_length=128, strip=False,
                                widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}))

    def __init__(self, *args, operador, **kwargs):
        super().__init__(*args, **kwargs)
        self.operador = operador

    def clean_nueva(self):
        return validar_clave(self.cleaned_data['nueva'], self.operador.usuario)

    def clean(self):
        datos = super().clean()
        if datos.get('nueva') and datos.get('nueva') != datos.get('confirmar'):
            self.add_error('confirmar', 'Las claves no coinciden.')
        return datos


def enviar_enlace(request, operador):
    enlace = request.build_absolute_uri(reverse('restablecer_clave', args=[crear_token(operador)]))
    send_mail(
        'Recupera tu clave de MoccaCream',
        f'Hola {operador.nombre}:\n\n'
        f'Recibimos una solicitud para crear una clave nueva para el usuario «{operador.usuario}».\n'
        f'Abre este enlace para hacerlo. Vence en 30 minutos y sirve una sola vez:\n\n{enlace}\n\n'
        'Si no pediste el cambio, ignora este correo: tu clave actual sigue funcionando.\n',
        None, [operador.correo],
    )


@never_cache
@require_http_methods(['GET', 'POST'])
def solicitar(request):
    formulario = FormularioSolicitud(request.POST or None)
    aviso = error = ''
    if not settings.HELADERIA_CORREO_ACTIVO and not settings.DEBUG:
        error = 'La recuperación por correo aún no está configurada. Pide a Administración una clave temporal.'
    elif request.method == 'POST' and formulario.is_valid():
        solicitudes = request.session.get('recuperaciones', 0)
        request.session['recuperaciones'] = solicitudes + 1
        operador = Operador.objects.filter(usuario=formulario.cleaned_data['usuario'].strip(), activo=True).exclude(correo='').first()
        recientes = operador and RegistroAuditoria.objects.filter(
            accion='acceso.recuperacion_solicitada', operador=operador, fecha__gte=timezone.now() - VIGENCIA).count()
        # La respuesta es la misma exista o no el usuario: así no se puede averiguar quién está registrado.
        if operador and solicitudes < MAX_POR_SESION and recientes < MAX_SOLICITUDES:
            try:
                enviar_enlace(request, operador)
            except OSError:
                error = 'No se pudo enviar el correo. Intenta más tarde o pide a Administración una clave temporal.'
            else:
                auditar('acceso.recuperacion_solicitada', f'Enlace de recuperación enviado a {operador.usuario}.',
                        operador=operador, ip=ip_de(request))
        if not error:
            aviso = AVISO_ENVIADO
            formulario = FormularioSolicitud()
    return render(request, 'recuperar.html', {'form': formulario, 'aviso': aviso, 'error': error, 'paso': 'solicitar'})


@never_cache
@require_http_methods(['GET', 'POST'])
@sensitive_post_parameters('nueva', 'confirmar')
def restablecer(request, token):
    operador = operador_del_token(token)
    if operador is None:
        return render(request, 'recuperar.html', {'paso': 'invalido'}, status=400)
    formulario = FormularioNuevaClave(request.POST or None, operador=operador)
    if request.method == 'POST' and formulario.is_valid():
        Operador.objects.filter(pk=operador.pk).update(
            clave_hash=make_password(formulario.cleaned_data['nueva']), debe_cambiar_clave=False,
            intentos_fallidos=0, bloqueado_hasta=None, version_sesion=F('version_sesion') + 1)
        auditar('acceso.recuperacion', f'{operador.usuario} creó una clave nueva con el enlace enviado a su correo.',
                operador=operador, ip=ip_de(request))
        return redirect(reverse('ingresar') + '?motivo=recuperada')
    return render(request, 'recuperar.html', {'form': formulario, 'operador': operador, 'paso': 'restablecer'})
