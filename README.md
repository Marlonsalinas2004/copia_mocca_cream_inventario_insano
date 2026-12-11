# MoccaCream

Caja local de MoccaCream con Django y SQLite. Guarda pedidos, cobros, inventario y comprobantes internos. Los comprobantes y sus XML llevan la marca **sin validez tributaria**.

## Ejecutar en Windows

Con Python instalado, abre PowerShell en la carpeta que contiene `manage.py`. Si el entorno `.venv` ya está preparado, ejecuta los dos últimos comandos.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py runserver
```

Abre [la caja local](http://127.0.0.1:8000/). La base nueva contiene el menú de MoccaCream y parte con inventario e historial vacíos.

**Primer ingreso.** Define la clave del administrador `admin` y, si lo prefieres, un PIN. Abre un turno en **Finanzas** para registrar cobros. Si pierdes el acceso de Administración en Windows, ejecuta `.\.venv\Scripts\python.exe manage.py restablecer_clave admin`.

## Usar la caja en la tablet

Para ejecutar toda la caja en Android, instala el APK descrito en [MoccaCream para Android](android/README.md). Para acceder desde el navegador de la tablet a una instancia que corre en Windows, usa el comando de red local que sigue.

Conecta la computadora y la tablet a la misma red Wi-Fi privada. En Windows, `ipconfig` muestra la **dirección IPv4** del adaptador que usa esa red. Sustituye `192.168.1.23` por esa dirección y ejecuta el comando desde la carpeta del proyecto:

```powershell
.\.venv\Scripts\python.exe manage.py demo_tablet 192.168.1.23
```

Abre en Chrome o Samsung Internet la dirección que imprime el comando. La computadora ejecuta Django y guarda la base SQLite, y la tablet usa el navegador como pantalla de caja. Si necesitas otro puerto, agrega `--puerto 8010` al comando.

**Ver orden** abre el carrito sin salir del catálogo. En horizontal, se abre desde la derecha. Puedes cerrarlo y volver a abrirlo con el pedido intacto. Las tablas anchas se pueden deslizar para mostrar las demás columnas.

## Usar los módulos

- **Punto de venta.** Elige **Consumidor final** o **Con datos del cliente** antes de registrar el cobro. La segunda opción admite cédula, RUC o pasaporte y guarda los datos del comprador en el comprobante. Registra efectivo o transferencia, referencias, descuentos y propinas.
- **Productos.** En **Gestión → Catálogos** puedes editar precios y tamaños, asignar recetas y configurar opciones de sabor. En **Productos → Editar**, elige **Foto del producto** para cambiar la miniatura y guarda el producto. El helado suave muestra **Precio pendiente** hasta que se registre su precio y se habilite para la venta.
- **Inventario.** Consulta cantidades por local en gramos, mililitros o unidades. Usa **Nuevo insumo** para cargar existencias iniciales y **Ajustar stock** para registrar una reposición, un conteo, una merma o un cambio de mínimo. El filtro **Solo stock bajo** muestra también los insumos agotados.
- **Historial.** Consulta los totales del día, busca por folio o filtra por fecha y medio de pago. Abre el comprobante desde una venta registrada.
- **Finanzas.** Abre la caja con un fondo inicial y registra ingresos, retiros o gastos. Si habrá otro turno en la misma fecha, usa **Cerrar solo el turno**. Al terminar el día, **Cerrar caja del día** guarda el efectivo esperado, el contado y la diferencia. Si queda un turno abierto de ayer, ciérralo antes de abrir caja y cobrar en la jornada de hoy.
- **Ajustes.** Cambia el nombre del negocio y de la caja, el medio de pago inicial y el descuento máximo que se puede aplicar sin autorización. Si hay un respaldo de la base anterior, puedes guardarlo desde esta pantalla.

La orden se conserva al recargar la pestaña. Si se corta la conexión durante el cobro, usa **Reintentar el mismo cobro** para confirmar la operación con el mismo identificador.

Cada venta confirmada descuenta los ingredientes de las recetas, incluidos los toppings, y registra el consumo con el folio de la venta. Un producto sin receta se puede vender sin descontar existencias. Los comprobantes conservan los nombres, precios y toppings registrados al cobrar.

**Imprimir copia** registra el intento y abre el diálogo de impresión del navegador con un formato apto para papel térmico de 80 mm.

## Inventario, recetas y medidas

La caja **solo vende lo que tiene receta y stock suficiente**. Cada venta descuenta los ingredientes del tamaño elegido, los sabores o extras y el empaque del tamaño (vaso, tapa). Si falta algo, el cobro se rechaza e indica qué insumo reponer. La regla se puede desactivar en **Ajustes**, aunque no se recomienda.

- **Gestión → Recetas y medidas → Recetas por producto.** Para cada tamaño: el vaso que usa, los insumos por porción y la marca **Medidas confirmadas**. También lo que consume cada sabor o extra. **Calcular los demás tamaños** copia la receta de un tamaño medido a los otros en proporción a la capacidad del vaso.
- **Gestión → Recetas y medidas → Tamaños y empaques.** Capacidad en ml y oz de cada vaso (bebidas calientes y frías por separado) y el empaque que se descuenta en cada venta.
- **Gestión → Catálogos → Fichas de insumos.** Unidad, tipo, stock mínimo y **presentación de compra** (por ejemplo, «Galón» con 3785 ml o «Torta entera» con 12 porciones).
- **Gestión → Conteo de inventario.** Registra lo contado físicamente, por presentación más lo suelto. El primer conteo de un insumo es su stock inicial; los siguientes son ajustes y requieren autorización de Administración.
- En **Inventario**, las reposiciones y mermas se pueden registrar en presentaciones.

La migración carga **medidas estimadas** para todo el menú, marcadas como «Estimada». Mídelas en el local, corrígelas y marca cada tamaño como confirmado. El inventario empieza en cero: registra el primer conteo antes de vender.

## Acceso y permisos

Cada persona ingresa con su usuario y su clave o PIN. **Cambiar operador** deja el punto de emisión elegido para que la siguiente persona entre con su PIN. La sesión no se cierra por inactividad; si quieres un límite, define los minutos en la variable `HELADERIA_INACTIVIDAD_MINUTOS`. Tras 5 intentos fallidos, el usuario queda bloqueado 5 minutos.

| Rol | Puede |
| --- | --- |
| Administración | Todas las funciones, incluidos inventario, compras, proveedores, costos, reportes, productos, ajustes, organización y auditoría. Autoriza las acciones sensibles. |
| Caja | Vender, ver las ventas y comprobantes de su punto de emisión y abrir y cerrar turnos. |

Para autorizar una acción desde la sesión de Caja, otra persona de Administración escribe su usuario y su clave o PIN:

- un descuento mayor al límite de **Ajustes** (10 % por defecto);
- retiros y gastos de efectivo, cierres de turno con diferencia y el cierre diario;
- la anulación de una venta. Quien registró la venta nunca puede autorizar su propia anulación.

**Gestión → Auditoría** muestra quién hizo cada acción, cuándo, desde qué punto e IP, y quién la autorizó: ingresos y fallos de acceso, permisos denegados, cambios de precio, descuentos, anulaciones, movimientos de caja e inventario, compras y cambios de operadores. La aplicación no permite editar ni borrar esos registros.

En **Gestión → Organización → Operadores**, la clave o el PIN que asigna Administración son temporales y el operador debe cambiarlos al ingresar. Cambiar el rol, el local, la clave o desactivar a un operador cierra sus sesiones abiertas. Los operadores se desactivan en lugar de borrarse para conservar su historial, y nadie puede cambiar su propio rol.

Al actualizar una base anterior, las cuentas de Supervisión y Bodega quedan inactivas con rol Caja. Su rol anterior queda registrado en la auditoría.

Los permisos de cada rol están en `caja/permisos.py` (`PERMISOS_POR_ROL`). `caja/test_permisos.py` comprueba cada rol contra cada pantalla.

## Clientes y privacidad

Al cobrar **Con datos del cliente**, la cédula, el RUC o el pasaporte identifican al cliente: si ya compró antes, sus datos se completan solos; si es nuevo, lo que se escribe queda guardado para la próxima compra. Un campo opcional vacío no borra el dato que ya estaba guardado.

**Gestión → Clientes** (Administración) permite buscar por identificación o nombre y ver la ficha con sus compras. Administración puede corregir o eliminar los datos de la ficha. Los comprobantes ya registrados conservan su copia. Cada consulta queda en la auditoría.

Los comprobantes con datos del cliente imprimen el **aviso de privacidad** configurado en **Ajustes**. Cada comprobante conserva el texto vigente al cobrar. El texto incluido es orientativo: revísalo con un profesional antes de usarlo con clientes reales.

## Gestión operativa

| Área | Registros y operaciones |
| --- | --- |
| Organización | Empresas, locales, puntos de emisión, operadores con roles, tipos de identificación y medios de pago. El punto de emisión elegido al ingresar y el operador que inició sesión determinan el ámbito del trabajo. |
| Catálogos | Productos, categorías, tarifas de IVA, unidades, insumos, variantes, recetas y grupos de opciones. |
| Compras | Proveedores, factura de compra y líneas de insumo con cantidades y costo unitario. La compra actualiza el saldo del local y registra el movimiento. |
| Finanzas | Turnos y cierre diario por punto de emisión. Reportes de ventas por local para el día, la semana de lunes a domingo, el mes o el año. Los cobros se agrupan por fecha de venta y las devoluciones por fecha de anulación, en la hora de Ecuador continental. |
| Comprobantes | Registros internos de ventas y anulaciones con impresión y exportación XML. La anulación revierte el importe y permite reponer los ingredientes descontados. |

`moccacream.sqlite3` es la base local de operación en Windows. `db.sqlite3` conserva la base de la versión anterior. Para usar otra base, indica su ruta en `HELADERIA_DB` antes de ejecutar la migración y arrancar el servidor.

## Despliegue en un hosting

Todas las cajas se conectan a la misma URL. Configura un punto de emisión por cajón físico en **Gestión → Organización → Puntos de emisión**. Este despliegue usa una instancia de la aplicación con SQLite en un volumen persistente del servidor. Incluye ese volumen en los respaldos del hosting.

### Descargar y recuperar un respaldo manual

Desde la cuenta de Administración principal, abre **Ajustes → Respaldo de la caja → Descargar respaldo**. El ZIP lleva la fecha y hora de Ecuador y contiene `moccacream.sqlite3` y los XML que la base guardaba en ese momento. En `xml/`, los comprobantes de pruebas del SRI están separados de los de operación. Las sesiones abiertas quedan fuera de la copia y la descarga se registra en Auditoría.

Guarda el ZIP en un lugar privado fuera del hosting. Para recuperar la instalación, extrae `moccacream.sqlite3`, conserva una copia de la base que vas a reemplazar y detén el servidor mientras colocas el archivo restaurado en la ruta de `HELADERIA_DB`. Arranca MoccaCream con la misma versión o una posterior que pueda aplicar sus migraciones. Conserva aparte los secretos del hosting y el certificado de firma.

El servidor necesita estas variables de entorno.

| Variable | Valor |
| --- | --- |
| `DJANGO_SETTINGS_MODULE` | `caja.settings_produccion` |
| `HELADERIA_SECRET_KEY` | Una clave aleatoria exclusiva del hosting. Puedes generarla con `python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"`. Guárdala entre los secretos del hosting. |
| `HELADERIA_HOSTS` | El dominio, por ejemplo `caja.ejemplo.com`, sin protocolo ni ruta. Se pueden separar varios dominios por comas. |
| `HELADERIA_DB` | Ruta absoluta al archivo SQLite en el volumen persistente. |
| `HELADERIA_PROXY_HTTPS` | `1` si un proxy de confianza termina HTTPS y sustituye la cabecera `X-Forwarded-Proto`. Deja el servidor WSGI accesible solo para ese proxy. |

Instala las dependencias, prepara la base y reúne los archivos estáticos.

```sh
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py collectstatic --noinput
python manage.py check --deploy
```

Si vas a conservar el historial local, coloca primero un respaldo consistente de `moccacream.sqlite3` en la ruta configurada. Si la base es nueva, ejecuta `python manage.py restablecer_clave admin` en la consola del servidor y asigna una clave temporal. Administración la cambia al ingresar. La configuración de producción solo permite activar la cuenta inicial desde la consola.

Sirve `/static/` desde el directorio `staticfiles/`. La aplicación WSGI es `caja.wsgi:application`. Este ejemplo inicia Gunicorn en un servidor Linux con el proxy en el mismo equipo.

```sh
python -m pip install gunicorn
gunicorn --bind 127.0.0.1:8000 --workers 1 --threads 4 caja.wsgi:application
```

### Verificar la firma electrónica

El verificador de firma comprueba la vigencia del PKCS#12 y hace una prueba local XAdES-BES con datos sintéticos.

```sh
python -m pip install -r requirements-firma-sri.txt
python manage.py verificar_firma_sri --certificado /ruta/privada/firma.p12
```

La consola pide la clave sin mostrarla. En el hosting, la ruta y la clave también se pueden configurar como secretos mediante `HELADERIA_FIRMA_P12` y `HELADERIA_FIRMA_CLAVE`. Guarda el certificado fuera del repositorio y de los directorios públicos.

### Enviar una factura al ambiente de pruebas del SRI

Con el RUC habilitado para **Factura** en **Pruebas**, el comando toma los datos fiscales del punto de emisión activo y prepara una venta ficticia de USD 1,00 a consumidor final para RIMPE Negocio Popular con IVA 0 %. La venta se construye en memoria y los XML firmados se guardan en `.sri-pruebas/`. Si tienes varios puntos activos, indica su ID con `--punto`.

Desde el aplicativo, ingresa como Administración y abre **Gestión → Pruebas SRI**. Elige el archivo `.p12`, escribe su contraseña y pulsa **Enviar factura de prueba**. Tras la recepción, pulsa **Consultar autorización**. También puedes seleccionar una prueba anterior del mismo punto y descargar su XML firmado. La pantalla comparte los secuenciales con la consola. Para ingresar los datos del certificado desde otro equipo, sirve la app por HTTPS o configura el certificado y su clave en el servidor.

También puedes preparar y enviar la factura desde la consola.

```powershell
.\.venv\Scripts\python.exe manage.py probar_factura_sri
.\.venv\Scripts\python.exe manage.py probar_factura_sri --enviar --secuencial 1 --certificado "C:\ruta\firma.p12"
```

El comando valida con el XSD de factura 2.1.0 incluido, publicado por el SRI y obtenido de la [copia versionada del paquete](https://github.com/OsirisRoman/sri-ecuador-go/tree/v0.2.0/esquema/xsd). El esquema XMLDSig es del W3C y conserva sus avisos originales. Para usar otra copia del [portal del SRI](https://www.sri.gob.ec/facturacion-electronica), agrega `--xsd "C:\ruta\factura_V2.1.0.xsd"` y mantén ambos esquemas en la misma carpeta. El comando admite la leyenda de Negocio Popular indicada en el anexo 22, incluso si la copia del XSD solo enumera la leyenda general de RIMPE.

Tras recibir `RECIBIDA`, el comando consulta la autorización y muestra el resultado. Si sigue pendiente o se interrumpe la conexión, copia la clave de acceso impresa y usa `python manage.py probar_factura_sri --consultar CLAVE`. Usa un secuencial de pruebas nuevo cuando generes otra factura y conserva los XML para recuperar sus claves.

### Probar la facturación desde el punto de venta

Prepara una copia de SQLite llamada `moccacream-sri-pruebas.sqlite3` en la raíz del proyecto. Conserva esta copia entre ensayos para que la caja mantenga su numeración y sus facturas pendientes.

```powershell
.\.venv\Scripts\python.exe manage.py migrate --settings=caja.settings_pruebas_sri
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8001 --settings=caja.settings_pruebas_sri
```

En la caja de pruebas, usa las existencias de la copia y datos de comprador de ensayo. Configura `HELADERIA_FIRMA_P12` con la ruta privada al certificado y `HELADERIA_FIRMA_CLAVE` con su contraseña para que el servidor cargue y verifique la firma al iniciar. Si hay más de un emisor activo, indica cuál con `HELADERIA_FIRMA_RUC`. También puedes activar la firma manualmente desde **Gestión → Pruebas SRI → Firma automática de cobros**.

Para desplegar esta caja de certificación en un hosting, usa `DJANGO_SETTINGS_MODULE=caja.settings_certificacion_host` y apunta `HELADERIA_DB` a una copia en el volumen persistente. Aplica los pasos de despliegue HTTPS y guarda el certificado y su contraseña en los secretos del hosting. Inicia la aplicación WSGI con un solo proceso de trabajo y sin precargarla en el proceso principal. El servidor conserva la clave privada en memoria y los reinicios vuelven a cargarla desde la configuración.

Al cobrar, la caja registra la factura pendiente y la envía desde ese servidor. Las consultas y los reintentos usan la misma clave de acceso.

El historial muestra el estado de la factura. Desde el comprobante puedes descargar el XML firmado y, cuando esté autorizado, el RIDE en PDF. Si la firma automática está desactivada, Administración puede firmar y enviar desde el comprobante. Los cobros de ensayo usan secuenciales desde `001000000`.
