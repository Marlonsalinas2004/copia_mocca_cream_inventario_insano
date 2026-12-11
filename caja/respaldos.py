from contextlib import closing
from pathlib import Path
import re
import sqlite3
from tempfile import NamedTemporaryFile, TemporaryDirectory, TemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile


def respaldar_sqlite(origen, destino):
    origen, destino = Path(origen).resolve(strict=True), Path(destino).resolve()
    with NamedTemporaryFile(dir=destino.parent, suffix='.sqlite3', delete=False) as temporal:
        copia = Path(temporal.name)
    try:
        with closing(sqlite3.connect(origen.as_uri() + '?mode=ro', uri=True)) as base:
            with closing(sqlite3.connect(copia)) as respaldo:
                base.backup(respaldo, pages=256)
                if respaldo.execute('PRAGMA quick_check').fetchone() != ('ok',):
                    raise sqlite3.DatabaseError('El respaldo no pasó la comprobación de SQLite.')
        copia.replace(destino)
    finally:
        copia.unlink(missing_ok=True)
    return destino


def empaquetar_respaldo(origen):
    """Copia la base en uso y extrae los XML de esa misma instantánea."""
    archivo = TemporaryFile(mode='w+b', suffix='.zip')
    try:
        with TemporaryDirectory(prefix='moccacream-respaldo-') as carpeta:
            copia = respaldar_sqlite(origen, Path(carpeta) / 'moccacream.sqlite3')
            with closing(sqlite3.connect(copia)) as base:
                base.execute('PRAGMA journal_mode=DELETE')
                base.execute('PRAGMA secure_delete=ON')
                with base:
                    base.execute('DELETE FROM django_session')
                with ZipFile(archivo, 'w', compression=ZIP_DEFLATED, compresslevel=3) as zip_respaldo:
                    zip_respaldo.write(copia, arcname=copia.name)
                    guardar_xml(base, zip_respaldo)
        archivo.seek(0)
        return archivo
    except BaseException:
        archivo.close()
        raise


def guardar_xml(base, archivo):
    comprobantes = base.execute('''
        SELECT id, fecha_emision, clave_acceso, sri_caja_pruebas, sri_firmado, estado_sri, xml_demo
        FROM caja_comprobanteelectronico WHERE xml_demo <> '' ORDER BY fecha_emision, id
    ''')
    for pk, fecha, clave, pruebas, firmado, estado, xml in comprobantes:
        ambiente = 'sri-pruebas' if pruebas else 'operacion'
        clase = 'firmados' if firmado else 'internos' if estado == 'interno' else 'sin-firmar'
        mes = f'{fecha[:4]}/{fecha[5:7]}' if re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', fecha) else 'sin-fecha'
        nombre = clave if re.fullmatch(r'[0-9]{49}', clave) else f'comprobante-{pk}'
        archivo.writestr(f'xml/{ambiente}/{clase}/{mes}/{nombre}.xml', xml.encode('utf-8'))
