FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DJANGO_SETTINGS_MODULE=caja.settings_certificacion_host

WORKDIR /app

COPY requirements.txt requirements-firma-sri.txt requirements-produccion.txt ./
RUN pip install -r requirements-produccion.txt

COPY . .

# collectstatic necesita las variables obligatorias de producción; aquí solo se usan valores de construcción.
RUN HELADERIA_SECRET_KEY=construccion HELADERIA_HOSTS=localhost HELADERIA_DB=/tmp/construccion.sqlite3 \
    python manage.py collectstatic --noinput

RUN chmod +x iniciar.sh
EXPOSE 10000
CMD ["./iniciar.sh"]
