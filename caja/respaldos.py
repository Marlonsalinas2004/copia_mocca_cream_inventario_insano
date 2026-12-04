from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile


def respaldar_sqlite(origen, destino):
    origen, destino = Path(origen).resolve(strict=True), Path(destino).resolve()
    with NamedTemporaryFile(dir=destino.parent, suffix='.sqlite3', delete=False) as temporal:
        copia = Path(temporal.name)
    try:
        with closing(sqlite3.connect(origen.as_uri() + '?mode=ro', uri=True)) as base:
            with closing(sqlite3.connect(copia)) as respaldo:
                base.backup(respaldo)
                if respaldo.execute('PRAGMA quick_check').fetchone() != ('ok',):
                    raise sqlite3.DatabaseError('El respaldo no pasó la comprobación de SQLite.')
        copia.replace(destino)
    finally:
        copia.unlink(missing_ok=True)
    return destino
