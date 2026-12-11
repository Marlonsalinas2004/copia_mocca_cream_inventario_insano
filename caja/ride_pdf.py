"""RIDE en PDF para facturas autorizadas en certificación."""

from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from django.utils import timezone
from reportlab.lib.colors import HexColor, white
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Image, KeepTogether, LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .ride_sri import desglose_totales_ride, etiqueta_pago_ride


TINTA = HexColor('#33231c')
CAFE = HexColor('#6b3b29')
CREMA = HexColor('#fbf3e9')
LINEA = HexColor('#e5d6cb')
LOGO = Path(__file__).with_name('static') / 'caja' / 'moccacream-logo.png'


def crear_ride_pdf(comprobante, datos):
    salida = BytesIO()
    documento = SimpleDocTemplate(salida, pagesize=A4, leftMargin=42, rightMargin=42, topMargin=44, bottomMargin=40,
                                  title=f'RIDE {datos["numero"]}', author=datos['razonSocial'])
    texto = ParagraphStyle('Texto', fontName='Helvetica', fontSize=9, leading=13, textColor=TINTA)
    titulo = ParagraphStyle('Título', parent=texto, fontName='Helvetica-Bold', fontSize=17, leading=21)
    etiqueta = ParagraphStyle('Etiqueta', parent=texto, fontName='Helvetica-Bold', textColor=CAFE)
    cabecera = ParagraphStyle('Cabecera de tabla', parent=etiqueta, textColor=white)
    derecha = ParagraphStyle('Importe', parent=texto, alignment=TA_RIGHT)
    nota = ParagraphStyle('Notas', parent=texto, fontSize=8, leading=11)

    def campo(nombre, valor):
        return Paragraph(f'<b>{escape(nombre)}</b> {escape(valor or "")}', texto)

    def dinero(valor):
        return f'${valor.replace(".", ",")}'

    nombre = datos['nombreComercial'] or datos['razonSocial']
    marca = Image(str(LOGO), width=132, height=44) if nombre.casefold() == 'moccacream' and LOGO.is_file() else Paragraph(escape(nombre), titulo)
    fecha_aut = timezone.localtime(comprobante.fecha_autorizacion).strftime('%d/%m/%Y %H:%M:%S') if comprobante.fecha_autorizacion else ''
    encabezado = Table([[marca, [Paragraph('FACTURA ELECTRÓNICA', titulo),
                                 campo('N.º', datos['numero']), Paragraph('AMBIENTE DE PRUEBAS', etiqueta)]]],
                       colWidths=[155, documento.width - 155], style=[
                           ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                           ('BACKGROUND', (0, 0), (-1, -1), CREMA),
                           ('TOPPADDING', (0, 0), (-1, -1), 12), ('BOTTOMPADDING', (0, 0), (-1, -1), 12),
                       ])
    emisor = [Paragraph('Emisor', etiqueta), Paragraph(escape(datos['razonSocial']), texto), campo('RUC', datos['ruc'])]
    if datos['dirMatriz'] == datos['dirEstablecimiento']:
        emisor.append(campo('Matriz y establecimiento:', datos['dirMatriz']))
    else:
        emisor.extend([campo('Matriz:', datos['dirMatriz']), campo('Establecimiento:', datos['dirEstablecimiento'])])
    emisor.append(campo('Obligado a llevar contabilidad:', datos['obligadoContabilidad']))
    if datos['contribuyenteRimpe']:
        emisor.append(Paragraph(escape(datos['contribuyenteRimpe']), texto))
    if datos['agenteRetencion']:
        emisor.append(campo('Agente de retención:', datos['agenteRetencion']))
    if datos['contribuyenteEspecial']:
        emisor.append(campo('Contribuyente especial:', datos['contribuyenteEspecial']))
    autorizacion = [Paragraph('Autorización del SRI', etiqueta), campo('Fecha:', fecha_aut),
                    campo('Emisión:', 'Normal' if datos['tipoEmision'] == '1' else datos['tipoEmision']),
                    Paragraph('Clave de acceso y número de autorización', texto),
                    Paragraph(escape(comprobante.clave_acceso), nota)]
    if comprobante.numero_autorizacion != comprobante.clave_acceso:
        autorizacion[-2] = Paragraph('Clave de acceso', texto)
        autorizacion.append(campo('N.º de autorización:', comprobante.numero_autorizacion))
    bloques = Table([[emisor, autorizacion]], colWidths=[documento.width * .54, documento.width * .46],
                    style=[('VALIGN', (0, 0), (-1, -1), 'TOP'), ('BOX', (0, 0), (-1, -1), .6, LINEA),
                           ('LINEBEFORE', (1, 0), (1, 0), .6, LINEA), ('LEFTPADDING', (0, 0), (-1, -1), 10),
                           ('TOPPADDING', (0, 0), (-1, -1), 8), ('BOTTOMPADDING', (0, 0), (-1, -1), 8)])
    comprador = [Paragraph('Comprador', etiqueta), campo('Nombre:', datos['razonSocialComprador']),
                 campo('Identificación:', datos['identificacionComprador']), campo('Fecha de emisión:', datos['fechaEmision'])]
    if datos['direccionComprador']:
        comprador.append(campo('Dirección:', datos['direccionComprador']))

    filas = [[Paragraph(c, cabecera) for c in ('Código', 'Descripción', 'Cant.', 'P. unit.', 'Descuento', 'Subtotal')]]
    # Las adiciones (código ADI-) se muestran dentro del bloque de su producto: mismo fondo, con sangría.
    estilo = [('BACKGROUND', (0, 0), (-1, 0), CAFE), ('VALIGN', (0, 0), (-1, -1), 'TOP'),
              ('TOPPADDING', (0, 0), (-1, -1), 6), ('BOTTOMPADDING', (0, 0), (-1, -1), 6)]
    grupo = -1
    for codigo, descripcion, cantidad, unitario, descuento, neto in datos['detalles']:
        adicion = codigo.startswith('ADI-')
        if adicion:
            nombre = Paragraph('&nbsp;&nbsp;&nbsp;+ ' + escape(descripcion.removeprefix('Adición ')), texto)
            estilo.append(('TOPPADDING', (0, len(filas)), (-1, len(filas)), 0))
        else:
            grupo += 1
            nombre = Paragraph(escape(descripcion), texto)
        filas.append([Paragraph(escape(codigo), nota), nombre,
                      Paragraph(escape(cantidad), derecha), Paragraph(escape(dinero(unitario)), derecha),
                      Paragraph(escape(dinero(descuento)), derecha), Paragraph(escape(dinero(neto)), derecha)])
        estilo.append(('BACKGROUND', (0, len(filas) - 1), (-1, len(filas) - 1), CREMA if grupo % 2 else white))
    items = LongTable(filas, repeatRows=1, colWidths=[108, documento.width - 326, 42, 55, 60, 61], style=TableStyle(estilo))
    pagos = [Paragraph('Forma de pago', etiqueta)]
    for codigo, monto in datos['pagos']:
        pagos.extend([Paragraph(escape(etiqueta_pago_ride(codigo)), texto), campo('Valor pagado:', dinero(monto))])
    totales = [Paragraph('Totales de la factura', etiqueta)]
    totales.extend(campo(f'{rotulo}:', dinero(monto)) for rotulo, monto in desglose_totales_ride(datos))
    totales.append(campo('Total a pagar (USD):', dinero(datos['importeTotal'])))
    resumen = Table([[pagos, totales]], colWidths=[documento.width * .54, documento.width * .46],
                    style=[('VALIGN', (0, 0), (-1, -1), 'TOP'), ('BACKGROUND', (1, 0), (1, 0), CREMA),
                           ('LEFTPADDING', (0, 0), (-1, -1), 10), ('TOPPADDING', (0, 0), (-1, -1), 8),
                           ('BOTTOMPADDING', (0, 0), (-1, -1), 8)])
    paginas = [encabezado, Spacer(1, 12), bloques, Spacer(1, 12), KeepTogether(comprador),
               Spacer(1, 12), items, Spacer(1, 12), KeepTogether([resumen, Spacer(1, 10),
               Paragraph('SIN VALIDEZ TRIBUTARIA · CERTIFICACIÓN SRI', etiqueta)])]
    def pie(canvas, doc):
        canvas.setFont('Helvetica', 8)
        canvas.setFillColor(TINTA)
        canvas.drawString(doc.leftMargin, 23, f'RIDE de prueba · {datos["numero"]}')
        canvas.drawRightString(A4[0] - doc.rightMargin, 23, f'Página {doc.page}')

    documento.build(paginas, onFirstPage=pie, onLaterPages=pie)
    return salida.getvalue()
