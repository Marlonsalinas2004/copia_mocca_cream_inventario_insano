from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4
from xml.etree.ElementTree import Element, SubElement, tostring

from django import forms
from django.db.models import Sum
from django.utils import timezone

from .models import (
    Cliente, ComprobanteElectronico, FormaPago, MetodoPago, MovimientoCaja, Operador,
    Pago, PuntoEmision, SesionCaja, TipoIdentificacion,
)
from .permisos import tiene


class ErrorOperacion(ValueError):
    pass


@dataclass(frozen=True)
class Contexto:
    punto: PuntoEmision
    operador: Operador
    ip: str | None = None

    @property
    def local(self):
        return self.punto.local

    @property
    def empresa(self):
        return self.punto.local.empresa

    def puede(self, permiso):
        return tiene(self.operador, permiso)


def contexto(request):
    """Contexto del operador que inició sesión. El middleware SesionOperador lo carga en cada petición."""
    ctx = getattr(request, 'ctx', None)
    if ctx is None:
        raise ErrorOperacion('Inicia sesión para continuar.')
    return ctx


def redondear(valor):
    return int(Decimal(valor).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def dinero(centavos):
    return f'{Decimal(centavos) / 100:,.2f}'.replace(',', '_').replace('.', ',').replace('_', '.')


def saldo_caja(sesion):
    return sesion.monto_inicial + sesion.movimientos.aggregate(total=Sum('monto', default=0))['total']


def sesion_abierta(punto):
    return SesionCaja.objects.filter(punto=punto, fecha_cierre__isnull=True).first()


def estado_caja(punto):
    sesion = sesion_abierta(punto)
    if sesion and sesion.fecha_operativa != timezone.localdate():
        return 'pendiente'
    return 'abierta' if sesion else 'cerrada'


class FormularioComprador(forms.Form):
    tipo = forms.ModelChoiceField(queryset=TipoIdentificacion.objects.exclude(codigo_sri='07'), to_field_name='codigo_sri')
    identificacion = forms.CharField(max_length=20)
    nombre = forms.CharField(max_length=200)
    direccion = forms.CharField(required=False, max_length=300)
    correo = forms.EmailField(required=False)
    telefono = forms.CharField(required=False, max_length=25)


def validar_comprador(datos):
    if datos is None or (isinstance(datos, dict) and datos.get('modo') == 'final'):
        return None
    if not isinstance(datos, dict) or datos.get('modo') != 'datos':
        raise ErrorOperacion('Elige consumidor final o ingresa los datos del cliente.')
    formulario = FormularioComprador(datos)
    if not formulario.is_valid():
        raise ErrorOperacion('Revisa el nombre, el tipo de identificación, el número y el correo del cliente.')
    comprador = formulario.cleaned_data
    codigo = comprador['tipo'].codigo_sri
    identificacion = comprador['identificacion']
    if identificacion == '9999999999999':
        raise ErrorOperacion('La identificación de consumidor final está reservada para esa opción.')
    if codigo in ('04', '05'):
        longitud = 13 if codigo == '04' else 10
        if not identificacion.isascii() or not identificacion.isdecimal() or len(identificacion) != longitud:
            raise ErrorOperacion(f'La identificación debe tener {longitud} dígitos para ese tipo.')
    return comprador


def guardar_cliente(empresa, datos):
    if datos is None:
        tipo = TipoIdentificacion.objects.get(codigo_sri='07')
        cliente, _ = Cliente.objects.get_or_create(empresa=empresa, identificacion='9999999999999',
                                                  defaults={'nombre': 'Consumidor final', 'tipo_identificacion': tipo})
        return cliente, {'tipo': '07', 'nombre': 'Consumidor final', 'identificacion': '9999999999999'}
    datos = dict(datos)
    tipo = datos.pop('tipo')
    identificacion = datos.pop('identificacion')
    cliente = Cliente.objects.filter(empresa=empresa, identificacion=identificacion).first()
    if cliente is None:
        cliente = Cliente.objects.create(empresa=empresa, identificacion=identificacion, tipo_identificacion=tipo, **datos)
    else:
        # La ficha se actualiza con lo que se escribió; un campo opcional vacío conserva el dato ya guardado.
        cliente.tipo_identificacion = tipo
        for campo, valor in datos.items():
            if valor or campo == 'nombre':
                setattr(cliente, campo, valor)
        cliente.save()
    ficha = {campo: getattr(cliente, campo) for campo in ('nombre', 'direccion', 'correo', 'telefono')}
    return cliente, ficha | {'tipo': tipo.codigo_sri, 'identificacion': identificacion}


PATRONES_IDENTIFICACION = {'04': r'[0-9]{13}', '05': r'[0-9]{10}', '06': r'[A-Za-z0-9]{5,20}'}


def datos_cliente(cliente):
    return {'tipo': cliente.tipo_identificacion.codigo_sri, 'nombre': cliente.nombre, 'correo': cliente.correo,
            'direccion': cliente.direccion, 'telefono': cliente.telefono}


def validar_pagos(datos, metodo, total, recibido):
    if datos is None:
        datos = [{'forma': metodo, 'valor': total}]
    if not isinstance(datos, list) or not datos:
        raise ErrorOperacion('Completa el medio de pago de la orden.')
    if len(datos) > 1:
        raise ErrorOperacion('Cada venta se cobra con un solo medio de pago.')
    formas = {forma.codigo: forma for forma in FormaPago.objects.filter(activa=True)}
    pagos = []
    usadas = set()
    for fila in datos:
        if not isinstance(fila, dict):
            raise ErrorOperacion('Revisa los medios de pago.')
        codigo, valor, referencia = fila.get('forma'), fila.get('valor'), fila.get('referencia', '')
        if (not isinstance(codigo, str) or codigo not in formas or codigo in usadas
                or type(valor) is not int or not 0 <= valor <= total
                or not isinstance(referencia, str) or len(referencia) > 50):
            raise ErrorOperacion('Revisa los importes y referencias de pago.')
        usadas.add(codigo)
        pagos.append((formas[codigo], valor, referencia.strip()))
    if sum(valor for _, valor, _ in pagos) != total or (len(pagos) > 1 and any(not valor for _, valor, _ in pagos)):
        raise ErrorOperacion('Los pagos deben sumar exactamente el total de la orden.')
    efectivo = next((valor for forma, valor, _ in pagos if forma.codigo == MetodoPago.EFECTIVO), None)
    if efectivo is None:
        return pagos, None, None
    recibido = efectivo if recibido is None else recibido
    if type(recibido) is not int or not efectivo <= recibido <= 999999999:
        raise ErrorOperacion('El efectivo recibido debe cubrir el importe en efectivo.')
    return pagos, recibido, recibido - efectivo


def registrar_pagos(venta, pagos):
    Pago.objects.bulk_create([Pago(venta=venta, forma=forma, valor=valor, referencia=ref) for forma, valor, ref in pagos])
    efectivo = sum(valor for forma, valor, _ in pagos if forma.codigo == MetodoPago.EFECTIVO)
    if efectivo:
        MovimientoCaja.objects.create(sesion=venta.sesion, operador=venta.operador, venta=venta,
                                      tipo='venta', monto=efectivo, motivo=f'Venta #{venta.pk:06d}')


def simular_emision(comprobante, resultado='autorizado'):
    comprobante.intentos += 1
    comprobante.estado_sri = resultado
    autorizado = resultado == 'autorizado'
    comprobante.numero_autorizacion = f'DEMO-{comprobante.clave_acceso[5:]}' if autorizado else ''
    comprobante.fecha_autorizacion = timezone.now() if autorizado else None
    comprobante.mensajes_sri = 'Autorización simulada.' if autorizado else 'Rechazo simulado. Puedes reintentar.'
    comprobante.save(update_fields=['intentos', 'estado_sri', 'numero_autorizacion', 'fecha_autorizacion', 'mensajes_sri'])


def emitir(venta, tipo=ComprobanteElectronico.Tipo.FACTURA, original=None, motivo=''):
    punto = PuntoEmision.objects.select_related('local__empresa').get(pk=venta.punto_id)
    campo = 'secuencial_factura' if tipo == ComprobanteElectronico.Tipo.FACTURA else 'secuencial_nota_credito'
    secuencial = getattr(punto, campo) + 1
    setattr(punto, campo, secuencial)
    punto.save(update_fields=[campo])
    doc = ComprobanteElectronico(venta=venta, punto=punto, original=original, tipo=tipo, secuencial=secuencial,
                                 fecha_emision=timezone.localdate(), clave_acceso=f'DEMO-{uuid4().hex}',
                                 valor_total=venta.total_centavos, motivo=motivo)
    raiz = Element('comprobanteDemo', {'tipo': tipo, 'numero': doc.numero, 'sinValidezTributaria': 'true'})
    SubElement(raiz, 'fecha').text = doc.fecha_emision.isoformat()
    SubElement(raiz, 'emisor', {'ruc': punto.local.empresa.ruc}).text = punto.local.empresa.razon_social
    SubElement(raiz, 'comprador', {'identificacion': venta.comprador.get('identificacion', '')}).text = venta.comprador.get('nombre', '')
    SubElement(raiz, 'totalCentavos').text = str(venta.total_centavos)
    if motivo:
        SubElement(raiz, 'motivo').text = motivo
    if original:
        SubElement(raiz, 'facturaOriginal').text = original.numero
    lineas = SubElement(raiz, 'detalle')
    for detalle in venta.detalles.all():
        SubElement(lineas, 'linea', {'cantidad': str(detalle.cantidad), 'importeCentavos': str(detalle.importe_centavos)}).text = detalle.nombre
    doc.xml_demo = tostring(raiz, encoding='unicode')
    doc.save()
    simular_emision(doc)
    return doc
