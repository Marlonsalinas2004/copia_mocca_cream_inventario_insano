# Nube de Azúcar

Caja de demostración para heladería con Django y SQLite. El catálogo, las ventas, el inventario, los ajustes y los registros de impresión se guardan localmente. Los pagos y el estado del SRI se simulan. El comprobante está marcado como **sin validez tributaria**.

## Ejecutar en Windows

Con Python instalado, abre PowerShell en la carpeta que contiene `manage.py`. Si el entorno `.venv` ya está preparado, ejecuta los dos últimos comandos.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py runserver
```

Abre [la caja local](http://127.0.0.1:8000/). Las migraciones incluyen helados, batidos, bebidas calientes, toppings y existencias de ejemplo.

## Usar la demo en la tablet

Conecta la computadora y la tablet a la misma red Wi-Fi privada. En Windows, `ipconfig` muestra la **dirección IPv4** del adaptador que usa esa red. Sustituye `192.168.1.23` por esa dirección y ejecuta el comando desde la carpeta del proyecto:

```powershell
.\.venv\Scripts\python.exe manage.py demo_tablet 192.168.1.23
```

Abre en Chrome o Samsung Internet la dirección que imprime el comando. La computadora ejecuta Django y guarda la base SQLite, y la tablet usa el navegador como pantalla de caja. Si necesitas otro puerto, agrega `--puerto 8010` al comando.

En vertical, **Ver orden** abre el pedido sin salir del catálogo. En horizontal, ambos paneles se muestran juntos y el botón de cobro queda al pie de la orden. Las tablas anchas se pueden deslizar para mostrar las demás columnas.

## Probar los módulos

- **Punto de venta.** Elige **Consumidor final** o **Con datos del cliente** antes de cobrar. La segunda opción admite cédula, RUC o pasaporte y guarda los datos del comprador en el comprobante. Puedes repartir el total entre medios de pago, indicar referencias, aplicar un descuento o agregar una propina.
- **Productos.** Crea o edita productos, IVA de ejemplo y recetas por porción. En **Gestión → Catálogos** puedes crear variantes, asignarles recetas propias y configurar grupos de opciones. El batido de vainilla tiene tamaño grande y **Copa a tu gusto** reparte 150 g entre los sabores elegidos e incluye un topping.
- **Inventario.** Consulta cantidades por local en gramos, mililitros o unidades. Usa **Nuevo insumo** para cargar existencias iniciales y **Ajustar stock** para registrar una reposición, un conteo, una merma o un cambio de mínimo. El filtro **Solo stock bajo** muestra también los insumos agotados.
- **Historial.** Consulta los totales del día, busca por folio o filtra por fecha y medio de pago. Abre el comprobante desde una venta registrada.
- **Finanzas.** Abre la caja con un fondo inicial y registra ingresos, retiros o gastos. Si habrá otro turno en la misma fecha, usa **Cerrar solo el turno**. Al terminar el día, **Cerrar caja del día** guarda el efectivo esperado, el contado y la diferencia. Si queda un turno abierto de ayer, ciérralo antes de abrir caja y cobrar en la jornada de hoy.
- **Ajustes.** Cambia el nombre del negocio y de la caja, el medio de pago inicial y el registro automático de impresión simulada. Los nuevos comprobantes guardan una copia de los nombres vigentes al cobrar.

La orden se conserva al recargar la pestaña. Si se corta la conexión durante el cobro, usa **Reintentar el mismo cobro** para confirmar la operación con el mismo identificador.

Cada venta confirmada descuenta los ingredientes de las recetas, incluidos los toppings, y registra el consumo con el folio de la venta. Un producto sin receta se puede vender sin descontar existencias. Los comprobantes conservan los nombres, precios y toppings registrados al cobrar.

**Imprimir copia** registra el intento y abre el diálogo de impresión del navegador con un formato apto para papel térmico de 80 mm.

## Gestión operativa

| Área | Registros y operaciones |
| --- | --- |
| Organización | Empresas, locales, puntos de emisión, operadores con roles, clientes, tipos de identificación y medios de pago. El punto y el operador seleccionados determinan el ámbito del trabajo. El perfil inicial `demo` permite probar la aplicación local desde el primer inicio. |
| Catálogos | Productos, categorías, tarifas de IVA demo, unidades, insumos, variantes, recetas y grupos de opciones. Las etiquetas de IVA son configurables y los precios se interpretan como importes con impuesto incluido. |
| Compras | Proveedores, factura de compra y líneas de insumo con cantidades y costo unitario. La compra actualiza el saldo del local y registra el movimiento. |
| Finanzas | Turnos y cierre diario por punto de emisión. Reportes de ventas por local para el día, la semana de lunes a domingo, el mes o el año. Los cobros se agrupan por fecha de venta y las devoluciones por fecha de la nota de crédito, en la hora de Ecuador continental. |
| Preparación | Borradores de pedido y estados de preparación. **Guardar borrador** permite retomar la orden desde esta sección sin consumir stock hasta que se confirme el cobro. |
| Comprobantes | Facturas y notas de crédito demo con secuencias por punto, estados de simulación, reintentos, XML local y marca de envío simulado. La nota revierte el importe completo y permite reponer los ingredientes descontados si corresponde. |

El XML se genera localmente y lleva la marca `sinValidezTributaria`. La autorización, los pagos y el envío por correo se manejan como simulación local.

`db.sqlite3` conserva los registros de los módulos. La migración asigna el inventario anterior al local principal y vincula las ventas históricas con los datos de demostración. Para probar con una base independiente, asigna una ruta nueva a `HELADERIA_DB` antes de ejecutar la migración y arrancar el servidor.
