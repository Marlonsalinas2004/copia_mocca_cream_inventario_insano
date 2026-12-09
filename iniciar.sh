#!/bin/sh
set -e

# El disco persistente solo está disponible al arrancar, no al construir: las migraciones se aplican aquí.
mkdir -p "$(dirname "$HELADERIA_DB")"
python manage.py migrate --noinput

# Render guarda los Secret Files como texto: el certificado .p12 se sube en base64 y se decodifica aquí.
if [ -f /etc/secrets/firma.p12.b64 ]; then
    umask 077
    base64 -d /etc/secrets/firma.p12.b64 > /tmp/firma.p12
    export HELADERIA_FIRMA_P12=/tmp/firma.p12
fi

# Un solo worker: la firma automática del SRI corre en un hilo dentro del proceso.
exec gunicorn caja.wsgi:application \
    --bind "0.0.0.0:${PORT:-10000}" \
    --workers 1 \
    --threads 4 \
    --timeout 120 \
    --access-logfile -
