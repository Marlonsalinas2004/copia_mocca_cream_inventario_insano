from django.conf import settings
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_POST

from .gestion_sri import FormularioFirmaSRI, permite_firma
from .firma_automatica import firma_activa
from .models import ComprobanteElectronico
from .operaciones import contexto
from .permisos import requiere, ventas_visibles


def comprobante_visible(request, token):
    if not settings.HELADERIA_CAJA_SRI_PRUEBAS:
        raise Http404
    return get_object_or_404(
        ComprobanteElectronico.objects.select_related('venta', 'punto__local__empresa'),
        sri_caja_pruebas=True, venta__in=ventas_visibles(contexto(request)), venta__token=token,
    )


def datos_ride_sri(request, comprobante):
    if comprobante is None or not comprobante.sri_caja_pruebas:
        return {}
    from .ride_sri import contenido_ride, desglose_totales_ride, etiqueta_pago_ride

    datos = contenido_ride(comprobante)
    datos['pagos'] = [(etiqueta_pago_ride(codigo), monto.replace('.', ',')) for codigo, monto in datos['pagos']]
    datos['totales'] = [(etiqueta, monto.replace('.', ',')) for etiqueta, monto in desglose_totales_ride(datos)]
    datos['importeTotal'] = datos['importeTotal'].replace('.', ',')
    datos['detalles'] = [(codigo, nombre, cantidad, unitario.replace('.', ','), descuento.replace('.', ','),
                          neto.replace('.', ',')) for codigo, nombre, cantidad, unitario, descuento, neto in datos['detalles']]
    datos['en_cola'] = comprobante.sri_automatico and comprobante.estado_sri in (
        ComprobanteElectronico.PENDIENTE, ComprobanteElectronico.RECIBIDO,
    ) and firma_activa(comprobante.venta.empresa_id, datos['ruc']) is not None
    aviso = request.session.get('aviso_factura_sri', {})
    if aviso.get('id') == comprobante.pk:
        datos['error'] = request.session.pop('aviso_factura_sri')['texto']
    datos['formulario'] = FormularioFirmaSRI()
    datos['permite_firma'] = permite_firma(request)
    return datos


@never_cache
@require_POST
@requiere('sri.pruebas')
@sensitive_post_parameters('clave_certificado')
def procesar_venta_sri(request, token):
    from .factura_sri import ErrorFacturaSRI
    from .facturacion_caja import procesar_comprobante
    from .firma_sri import ErrorFirma
    from .servicio_sri import ErrorServicioSRI

    comprobante = comprobante_visible(request, token)
    accion = request.POST.get('accion')
    try:
        if accion not in {'enviar', 'consultar'}:
            raise ErrorFacturaSRI('Elige enviar o consultar esta factura de prueba.')
        firma = None
        if accion == 'enviar' and not comprobante.sri_firmado:
            if not permite_firma(request):
                raise ErrorFacturaSRI('Abre la caja de pruebas en esta computadora o por HTTPS para ingresar la firma.')
            formulario = FormularioFirmaSRI(request.POST, request.FILES)
            if not formulario.is_valid():
                errores = ' '.join(texto for campo in formulario.errors.values() for texto in campo)
                raise ErrorFacturaSRI(errores)
            firma = formulario.abrir_firma()
        procesar_comprobante(comprobante.pk, transmitir=accion == 'enviar', firma=firma)
    except (ErrorFacturaSRI, ErrorFirma, ErrorServicioSRI) as exc:
        request.session['aviso_factura_sri'] = {'id': comprobante.pk, 'texto': str(exc)}
    return redirect('ride', token=token)


@never_cache
@require_GET
@requiere('ventas.ver_punto', 'ventas.ver_local')
def descargar_xml_venta_sri(request, token):
    comprobante = comprobante_visible(request, token)
    if not comprobante.sri_firmado:
        raise Http404
    respuesta = HttpResponse(comprobante.xml_demo, content_type='application/xml; charset=utf-8')
    respuesta['Content-Disposition'] = f'attachment; filename="factura-pruebas-{comprobante.clave_acceso}.xml"'
    return respuesta


@never_cache
@require_GET
@requiere('ventas.ver_punto', 'ventas.ver_local')
def descargar_ride_pdf(request, token):
    comprobante = comprobante_visible(request, token)
    if comprobante.estado_sri != ComprobanteElectronico.AUTORIZADO or not comprobante.sri_firmado:
        raise Http404
    try:
        from .ride_pdf import crear_ride_pdf
        from .ride_sri import contenido_ride
    except ImportError as exc:
        raise Http404('El servidor necesita las dependencias de generación del RIDE.') from exc
    datos = contenido_ride(comprobante)
    respuesta = HttpResponse(crear_ride_pdf(comprobante, datos), content_type='application/pdf')
    respuesta['Content-Disposition'] = f'attachment; filename="RIDE-pruebas-{datos["numero"]}.pdf"'
    return respuesta
