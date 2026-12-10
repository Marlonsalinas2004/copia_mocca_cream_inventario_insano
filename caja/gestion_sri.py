import os
from urllib.parse import urlencode, urlsplit

from django import forms
from django.core.paginator import Paginator
from django.http import FileResponse, Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_POST

from django.conf import settings
from .firma_automatica import activar_firma, detener_firma, error_firma_arranque, firma_activa
from .models import PRIMER_SECUENCIAL_CAJA_SRI
from .operaciones import contexto
from .permisos import CredencialBloqueada, auditar, requiere, verificar_credencial


class FormularioFirmaSRI(forms.Form):
    certificado = forms.FileField(label='Archivo de firma electrónica',
                                   widget=forms.ClearableFileInput(attrs={'accept': '.p12,.pfx'}))
    clave_certificado = forms.CharField(label='Contraseña del certificado', strip=False, max_length=4096,
                                       widget=forms.PasswordInput(attrs={'autocomplete': 'off'}))

    def clean_certificado(self):
        archivo = self.cleaned_data['certificado']
        if archivo.size > 1024 * 1024:
            raise forms.ValidationError('El archivo del certificado debe pesar hasta 1 MB.')
        return archivo

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.ruta_configurada = os.environ.get('HELADERIA_FIRMA_P12')
        self.clave_configurada = os.environ.get('HELADERIA_FIRMA_CLAVE') if self.ruta_configurada else None
        if self.ruta_configurada:
            self.fields.pop('certificado')
        if self.clave_configurada:
            self.fields.pop('clave_certificado')

    def abrir_firma(self):
        from .firma_sri import abrir_pkcs12, cargar_certificado

        clave = self.clave_configurada or self.cleaned_data['clave_certificado']
        if self.ruta_configurada:
            return cargar_certificado(self.ruta_configurada, clave)
        return abrir_pkcs12(self.cleaned_data['certificado'].read(), clave)


class FormularioPruebaSRI(FormularioFirmaSRI):
    secuencial = forms.IntegerField(label='Secuencial de prueba', min_value=1, max_value=PRIMER_SECUENCIAL_CAJA_SRI - 1)
    field_order = ['secuencial', 'certificado', 'clave_certificado']


def conexion_para_credenciales(request):
    if request.is_secure():
        return True
    destinos_locales = {'127.0.0.1', '::1', 'localhost'}
    return (request.META.get('REMOTE_ADDR') in destinos_locales
            and urlsplit(f'//{request.get_host()}').hostname in destinos_locales)


def url_prueba(secuencial):
    return f'{reverse("gestion")}?{urlencode({"seccion": "sri", "prueba": secuencial})}#resultado-sri'


def panel_sri(request, ctx):
    try:
        from .factura_sri import ErrorFacturaSRI
        from .firma_sri import ErrorFirma
        from .pruebas_sri import comprobantes_prueba, comprobante_prueba, firmar_factura, preparar_factura
        from .servicio_sri import ErrorServicioSRI, consultar_factura, enviar_factura
    except ImportError:
        return {'aviso': 'Para probar el SRI desde esta instalación, abre HeladeriaApp en el servidor con las dependencias de firma instaladas.'}, None

    try:
        comprobantes = comprobantes_prueba(ctx.punto)
    except ErrorFacturaSRI as exc:
        return {'aviso': str(exc)}, None
    por_secuencial = {registro.secuencial: registro for registro in comprobantes}
    seleccion = request.GET.get('prueba')
    registro = por_secuencial.get(seleccion.zfill(9)) if seleccion else next(iter(comprobantes), None)
    siguiente = int(comprobantes[0].secuencial) + 1 if comprobantes else 1
    permite_envio = permite_firma(request)
    accion = request.POST.get('accion')
    formulario = FormularioPruebaSRI(
        request.POST if accion == 'enviar' and permite_envio else None,
        request.FILES if accion == 'enviar' and permite_envio else None,
        initial={'secuencial': siguiente if siguiente < PRIMER_SECUENCIAL_CAJA_SRI else None},
    )

    mensaje = error = ''
    fallo_consulta = False
    if seleccion and registro is None:
        error = 'Esa factura no está guardada en este punto de emisión.'
    if accion == 'enviar' and not permite_envio:
        error = 'Abre HeladeriaApp en esta computadora o mediante HTTPS para ingresar la firma electrónica.'
    if accion == 'enviar' and permite_envio and formulario.is_valid():
        secuencial = formulario.cleaned_data['secuencial']
        comprobante = comprobante_prueba(ctx.punto, secuencial)
        try:
            if comprobante.archivo.exists():
                raise ErrorFacturaSRI('Ese secuencial ya tiene una factura guardada. Consulta su autorización.')
            factura, esquema = preparar_factura(ctx.punto, secuencial)
            xml = firmar_factura(factura, esquema, *formulario.abrir_firma())
            comprobante.guardar(xml)
        except (ErrorFacturaSRI, ErrorFirma, ErrorServicioSRI) as exc:
            formulario.add_error(None, str(exc))
        except OSError:
            formulario.add_error(None, 'No se pudo guardar el XML de la factura de prueba.')
        else:
            try:
                resultado = enviar_factura(xml)
                comprobante.guardar_resultado(resultado)
                auditar('sri.prueba.enviada', f'Factura de prueba {comprobante.secuencial}: {resultado.estado}.',
                        ctx, secuencial=comprobante.secuencial)
            except (ErrorServicioSRI, OSError):
                request.session['sri_error_envio'] = comprobante.secuencial
            return None, redirect(url_prueba(secuencial))

    if accion == 'consultar':
        registro = por_secuencial.get(request.POST.get('secuencial', ''))
        if registro is None:
            error = 'Elige una factura guardada en este punto de emisión.'
        else:
            try:
                respuesta = consultar_factura(registro.clave_acceso())
                registro.guardar_resultado(respuesta)
                if respuesta.estado == 'PENDIENTE':
                    mensaje = 'El SRI todavía está procesando la factura. Puedes volver a consultar en unos segundos.'
            except (ErrorFacturaSRI, ErrorServicioSRI) as exc:
                error = str(exc)
                fallo_consulta = True
            except OSError:
                error = 'No se pudo leer la factura o guardar su autorización.'

    clave_acceso = resultado = None
    if registro is not None:
        try:
            clave_acceso = registro.clave_acceso()
            resultado = registro.resultado()
        except (ValueError, OSError, TypeError):
            error = error or 'No se pudo leer el XML o el resultado guardado de esta factura de prueba.'
        if fallo_consulta and resultado is not None and resultado.estado == 'AUTORIZADO':
            mensaje = 'No se pudo actualizar la consulta. Se muestra la autorización guardada.'
            error = ''
        if request.session.get('sri_error_envio') == registro.secuencial:
            request.session.pop('sri_error_envio')
            error = 'La factura se guardó. Consulta la autorización para confirmar si el SRI recibió el envío.'
    pagina = Paginator(comprobantes, 15).get_page(request.GET.get('pagina'))
    return {'formulario': formulario, 'permite_envio': permite_envio, 'registro': registro,
            'resultado': resultado, 'clave_acceso': clave_acceso, 'pagina': pagina, 'error': error, 'mensaje': mensaje,
            'firma_automatica': firma_activa(ctx.empresa.pk, ctx.empresa.ruc) is not None,
            'firma_configurada': firma_configurada_servidor(),
            'formulario_firma': FormularioFirmaSRI(),
            'aviso_firma': request.session.pop('aviso_firma_automatica', ''),
            'error_firma_arranque': error_firma_arranque()}, None


def permite_firma(request):
    return firma_configurada_servidor() or conexion_para_credenciales(request)


def firma_configurada_servidor():
    return bool(os.environ.get('HELADERIA_FIRMA_P12') and os.environ.get('HELADERIA_FIRMA_CLAVE'))


@never_cache
@require_POST
@requiere('sri.pruebas')
@sensitive_post_parameters('clave_certificado', 'clave_confirmacion')
def gestionar_firma_automatica(request):
    if not settings.HELADERIA_CAJA_SRI_PRUEBAS:
        raise Http404
    from .firma_sri import ErrorFirma

    ctx = contexto(request)
    accion = request.POST.get('accion')
    if accion == 'detener':
        # Desactivarla deja las facturas pendientes sin enviar al SRI: se confirma siempre con la clave de quien lo hace.
        try:
            confirmada = verificar_credencial(ctx.operador, request.POST.get('clave_confirmacion', ''),
                                              punto=ctx.punto, ip=ctx.ip, motivo='desactivar firma')
        except CredencialBloqueada as exc:
            confirmada, aviso = False, str(exc)
        else:
            aviso = 'Clave incorrecta. La firma automática sigue activa.'
        if confirmada:
            detener_firma(ctx.empresa.pk, ctx.empresa.ruc)
            auditar('sri.firma_desactivada', 'Firma automática desactivada: las facturas quedan pendientes hasta reactivarla.', ctx)
            aviso = 'Firma automática desactivada. Las facturas nuevas quedan pendientes hasta reactivarla o reiniciar.'
    elif accion != 'activar' or not permite_firma(request) or not ctx.empresa.ruc:
        aviso = 'Para activar la firma, configura el RUC y abre la caja de pruebas en esta computadora o mediante HTTPS.'
    else:
        formulario = FormularioFirmaSRI(request.POST, request.FILES)
        try:
            if not formulario.is_valid():
                raise ErrorFirma(' '.join(texto for campo in formulario.errors.values() for texto in campo))
            activar_firma(ctx.empresa.pk, ctx.empresa.ruc, formulario.abrir_firma())
            aviso = 'Firma automática activada para los próximos cobros de prueba.'
        except ErrorFirma as exc:
            aviso = str(exc)
    request.session['aviso_firma_automatica'] = aviso
    return redirect(f'{reverse("gestion")}?seccion=sri#firma-automatica')


@never_cache
@require_GET
@requiere('sri.pruebas')
def descargar_xml_prueba(request, secuencial):
    try:
        from .factura_sri import ErrorFacturaSRI
        from .pruebas_sri import comprobante_prueba
        from .servicio_sri import ErrorServicioSRI
    except ImportError as exc:
        raise Http404 from exc
    try:
        comprobante = comprobante_prueba(contexto(request).punto, secuencial)
        comprobante.clave_acceso()
        archivo = comprobante.archivo.open('rb')
    except (ErrorFacturaSRI, ErrorServicioSRI, OSError) as exc:
        raise Http404 from exc
    return FileResponse(archivo, as_attachment=True, filename=f'factura-pruebas-{comprobante.secuencial}.xml',
                        content_type='application/xml')
