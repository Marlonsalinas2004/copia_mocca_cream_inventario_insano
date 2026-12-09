from base64 import b64encode
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization.pkcs12 import load_key_and_certificates
from lxml import etree
import xmlsec


DS = 'http://www.w3.org/2000/09/xmldsig#'
XADES = 'http://uri.etsi.org/01903/v1.3.2#'
TIPO_PROPIEDADES = 'http://uri.etsi.org/01903#SignedProperties'


class ErrorFirma(ValueError):
    pass


def cargar_certificado(ruta, clave):
    try:
        contenido = Path(ruta).read_bytes()
    except OSError as exc:
        raise ErrorFirma('No se pudo leer el archivo del certificado.') from exc
    return abrir_pkcs12(contenido, clave)


def abrir_pkcs12(contenido, clave):
    try:
        privada, certificado, _ = load_key_and_certificates(contenido, clave.encode('utf-8'))
    except ValueError as exc:
        raise ErrorFirma('No se pudo abrir el PKCS#12. Revisa el archivo y su clave.') from exc
    if not isinstance(privada, rsa.RSAPrivateKey) or certificado is None:
        raise ErrorFirma('El archivo debe incluir un certificado y su clave privada RSA.')
    publica = certificado.public_key()
    if privada.key_size < 2048 or not isinstance(publica, rsa.RSAPublicKey) or privada.public_key().public_numbers() != publica.public_numbers():
        raise ErrorFirma('El certificado debe corresponder a una clave RSA de al menos 2048 bits.')
    if not certificado.not_valid_before_utc <= datetime.now(timezone.utc) <= certificado.not_valid_after_utc:
        raise ErrorFirma('El certificado está fuera de su período de vigencia.')
    try:
        uso = certificado.extensions.get_extension_for_class(x509.KeyUsage).value
    except x509.ExtensionNotFound:
        uso = None
    if uso is not None and not (uso.digital_signature or uso.content_commitment):
        raise ErrorFirma('El certificado no admite firma electrónica.')
    return privada, certificado


def texto(nodo, espacio, campo, valor):
    etree.SubElement(nodo, f'{{{espacio}}}{campo}').text = str(valor)


def agregar_datos_certificado(firma, certificado, id_certificado):
    info = xmlsec.template.ensure_key_info(firma, id=id_certificado)
    datos = xmlsec.template.add_x509_data(info)
    texto(datos, DS, 'X509Certificate', b64encode(certificado.public_bytes(serialization.Encoding.DER)).decode('ascii'))
    return info


def propiedades_firma(firma, certificado, id_propiedades, id_documento):
    objeto = etree.SubElement(firma, f'{{{DS}}}Object')
    cualificadas = etree.SubElement(objeto, f'{{{XADES}}}QualifyingProperties', nsmap={'etsi': XADES},
                                   Target=f'#{firma.get("Id")}')
    propiedades = etree.SubElement(cualificadas, f'{{{XADES}}}SignedProperties', Id=id_propiedades)
    firma_props = etree.SubElement(propiedades, f'{{{XADES}}}SignedSignatureProperties')
    texto(firma_props, XADES, 'SigningTime', datetime.now(timezone.utc).isoformat(timespec='seconds'))
    certificados = etree.SubElement(firma_props, f'{{{XADES}}}SigningCertificate')
    cert = etree.SubElement(certificados, f'{{{XADES}}}Cert')
    digest = etree.SubElement(cert, f'{{{XADES}}}CertDigest')
    etree.SubElement(digest, f'{{{DS}}}DigestMethod', Algorithm=xmlsec.Transform.SHA1.href)
    texto(digest, DS, 'DigestValue', b64encode(certificado.fingerprint(hashes.SHA1())).decode('ascii'))
    emisor = etree.SubElement(cert, f'{{{XADES}}}IssuerSerial')
    texto(emisor, DS, 'X509IssuerName', certificado.issuer.rfc4514_string())
    texto(emisor, DS, 'X509SerialNumber', certificado.serial_number)
    datos_props = etree.SubElement(propiedades, f'{{{XADES}}}SignedDataObjectProperties')
    formato = etree.SubElement(datos_props, f'{{{XADES}}}DataObjectFormat', ObjectReference=f'#{id_documento}')
    texto(formato, XADES, 'MimeType', 'text/xml')
    return propiedades


def firmar_xml(raiz, privada, certificado):
    """Añade la firma XAdES-BES del SRI a un árbol XML construido por la aplicación."""
    tiene_firma = any(nodo.tag == f'{{{DS}}}Signature' for nodo in raiz.iter())
    if raiz.get('id') != 'comprobante' or raiz.getroottree().docinfo.doctype or tiene_firma:
        raise ErrorFirma('El XML debe tener id comprobante y estar sin firmar.')
    raiz = deepcopy(raiz)
    sufijo = uuid4().hex
    id_certificado, id_propiedades, id_documento = (f'{nombre}-{sufijo}' for nombre in ('Cert', 'Prop', 'Doc'))
    # El perfil del SRI (ficha 2.34, sección 6 y anexo 14) exige RSA-SHA1 y tres referencias.
    firma = xmlsec.template.create(raiz, xmlsec.Transform.C14N, xmlsec.Transform.RSA_SHA1,
                                  id=f'Firma-{sufijo}', ns='ds')
    raiz.append(firma)
    xmlsec.template.add_reference(firma, xmlsec.Transform.SHA1, uri=f'#{id_propiedades}', type=TIPO_PROPIEDADES)
    xmlsec.template.add_reference(firma, xmlsec.Transform.SHA1, uri=f'#{id_certificado}')
    referencia = xmlsec.template.add_reference(firma, xmlsec.Transform.SHA1, id=id_documento, uri='#comprobante')
    xmlsec.template.add_transform(referencia, xmlsec.Transform.ENVELOPED)
    info = agregar_datos_certificado(firma, certificado, id_certificado)
    propiedades = propiedades_firma(firma, certificado, id_propiedades, id_documento)
    contexto = xmlsec.SignatureContext()
    contexto.register_id(raiz, 'id')
    contexto.register_id(info, 'Id')
    contexto.register_id(propiedades, 'Id')
    contexto.key = xmlsec.Key.from_memory(
        privada.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()), xmlsec.KeyFormat.PEM,
    )
    try:
        contexto.sign(firma)
    except xmlsec.Error as exc:
        raise ErrorFirma('No se pudo crear la firma XML con el perfil exigido por el SRI.') from exc
    return etree.tostring(raiz, encoding='UTF-8', xml_declaration=True)


def probar_firma(privada, certificado):
    """Firma y verifica datos sintéticos, sin persistir el resultado."""
    prueba = etree.Element('pruebaFirma', id='comprobante')
    etree.SubElement(prueba, 'uso').text = 'Verificación local de MoccaCream'
    raiz = etree.fromstring(firmar_xml(prueba, privada, certificado))
    firma = raiz.find(f'{{{DS}}}Signature')
    contexto = xmlsec.SignatureContext()
    contexto.register_id(raiz, 'id')
    contexto.register_id(firma.find(f'{{{DS}}}KeyInfo'), 'Id')
    contexto.register_id(firma.find(f'.//{{{XADES}}}SignedProperties'), 'Id')
    contexto.key = xmlsec.Key.from_memory(certificado.public_bytes(serialization.Encoding.PEM), xmlsec.KeyFormat.CERT_PEM)
    try:
        contexto.verify(firma)
    except xmlsec.Error as exc:
        raise ErrorFirma('La comprobación de la firma XML no fue válida.') from exc
