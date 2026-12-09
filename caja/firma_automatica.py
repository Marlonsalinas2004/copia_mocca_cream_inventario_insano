"""Firma de certificación cargada al iniciar o habilitada por Administración."""

import logging
import os
from datetime import timedelta
from threading import Event, Lock, Thread

from django.conf import settings
from django.db import DatabaseError, close_old_connections
from django.db.models import Q
from django.utils import timezone

from .models import ComprobanteElectronico, PuntoEmision


log = logging.getLogger(__name__)
_firmas = {}
_candado = Lock()
_aviso = Event()
_trabajador = None
_error_arranque = ''


def error_firma_arranque():
    return _error_arranque


def activar_firma_al_arrancar():
    """Carga la firma del emisor cuando el servidor WSGI incorpora secretos de certificación."""
    global _error_arranque
    if not settings.HELADERIA_CAJA_SRI_PRUEBAS:
        return
    ruta = os.environ.get('HELADERIA_FIRMA_P12')
    clave = os.environ.get('HELADERIA_FIRMA_CLAVE')
    _error_arranque = ''
    if not clave:
        return  # Una ruta sin clave permite ingresar la contraseña manualmente.
    if not ruta:
        _error_arranque = 'Configura HELADERIA_FIRMA_P12 para cargar la firma al iniciar.'
    else:
        try:
            from .firma_sri import ErrorFirma, cargar_certificado, probar_firma
        except ImportError:
            _error_arranque = 'Instala las dependencias de firma electrónica para activar la firma al iniciar.'
        else:
            try:
                puntos = PuntoEmision.objects.filter(activo=True, local__activo=True,
                    local__empresa__ruc__regex=r'^[0-9]{13}$')
                ruc_configurado = os.environ.get('HELADERIA_FIRMA_RUC', '').strip()
                if ruc_configurado:
                    puntos = puntos.filter(local__empresa__ruc=ruc_configurado)
                emisores = list(puntos.order_by().values_list('local__empresa_id', 'local__empresa__ruc').distinct()[:2])
                if len(emisores) != 1:
                    raise ErrorFirma('La firma al iniciar necesita un emisor activo único. Puedes indicarlo con HELADERIA_FIRMA_RUC.')
                firma = cargar_certificado(ruta, clave)
                probar_firma(*firma)
                activar_firma(*emisores[0], firma)
            except ErrorFirma as exc:
                _error_arranque = str(exc)
            except DatabaseError:
                _error_arranque = 'La firma al iniciar no pudo consultar el emisor. Revisa la conexión y las migraciones de la base.'
    if _error_arranque:
        log.warning('%s', _error_arranque)


def firma_activa(empresa_id, ruc):
    if not settings.HELADERIA_CAJA_SRI_PRUEBAS:
        return None
    with _candado:
        firma = _firmas.get((empresa_id, ruc))
        if firma and firma[1].not_valid_after_utc >= timezone.now():
            return firma
        _firmas.pop((empresa_id, ruc), None)
        return None


def activar_firma(empresa_id, ruc, firma):
    global _trabajador
    if not settings.HELADERIA_CAJA_SRI_PRUEBAS:
        return
    with _candado:
        _firmas[(empresa_id, ruc)] = firma
        if _trabajador is None or not _trabajador.is_alive():
            _trabajador = Thread(target=atender_cola, daemon=True, name='sri-certificacion')
            _trabajador.start()
    despertar_cola()


def detener_firma(empresa_id, ruc):
    with _candado:
        _firmas.pop((empresa_id, ruc), None)


def despertar_cola():
    _aviso.set()


def procesar_pendientes():
    from .factura_sri import ErrorFacturaSRI
    from .facturacion_caja import procesar_comprobante
    from .firma_sri import ErrorFirma
    from .servicio_sri import ErrorServicioSRI

    ahora = timezone.now()
    with _candado:
        empresas = {empresa_id for empresa_id, _ in _firmas}
    if not empresas:
        return
    doc = ComprobanteElectronico
    pendientes = doc.objects.filter(
        sri_caja_pruebas=True, sri_automatico=True, estado_sri__in=(doc.PENDIENTE, doc.RECIBIDO),
        venta__empresa_id__in=empresas,
    ).filter(
        Q(sri_proximo_intento__isnull=True) | Q(sri_proximo_intento__lte=ahora),
        Q(sri_reserva_hasta__isnull=True) | Q(sri_reserva_hasta__lte=ahora),
    ).select_related('venta').order_by('sri_proximo_intento', 'pk')
    for comprobante in list(pendientes[:20]):
        firma = firma_activa(comprobante.venta.empresa_id, comprobante.clave_acceso[10:23])
        if firma is None:
            continue
        try:
            procesar_comprobante(comprobante.pk, transmitir=comprobante.estado_sri == doc.PENDIENTE, firma=firma)
        except (ErrorFacturaSRI, ErrorFirma, ErrorServicioSRI):
            doc.objects.filter(pk=comprobante.pk, sri_reserva_hasta__isnull=True,
                               estado_sri__in=(doc.PENDIENTE, doc.RECIBIDO)).update(
                sri_proximo_intento=timezone.now() + timedelta(minutes=1),
                mensajes_sri='La emisión automática no pudo continuar. Revisa el comprobante en el historial.',
            )


def atender_cola():
    while True:
        _aviso.wait(timeout=5)
        _aviso.clear()
        close_old_connections()
        try:
            procesar_pendientes()
        except Exception:
            log.exception('No se pudo procesar la cola de facturación de certificación.')
        finally:
            close_old_connections()
