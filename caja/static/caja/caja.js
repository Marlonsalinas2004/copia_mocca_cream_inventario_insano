'use strict';

const id = nombre => document.getElementById(nombre);
const app = id('app');
const cobro = id('cobro');
const botonCobrar = id('boton-cobrar');
const accesoOrden = id('ver-orden');
const panelOrden = id('orden-dialogo');
const orden = id('orden');
const ordenDesplegable = matchMedia('(orientation: landscape), (max-width: 920px)');
const medios = [...cobro.querySelectorAll('[name=pago]')];
// Los pagos con tarjeta (crédito o débito) exigen el número de autorización del voucher.
const TARJETAS = ['tarjeta', 'debito'];
const config = JSON.parse(id('config-json').textContent);
const numero = new Intl.NumberFormat('es-EC', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const fechaCorta = new Intl.DateTimeFormat('es-EC', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'America/Guayaquil' });
const normalizar = texto => texto.toLocaleLowerCase('es').normalize('NFD').replace(/\p{Diacritic}/gu, '');
const usd = centavos => '$' + numero.format(centavos / 100);
const decimal = centavos => (centavos / 100).toFixed(2).replace('.', ',');
const plural = (cantidad, singular, plural) => `${cantidad} ${cantidad === 1 ? singular : plural}`;
const medioActual = () => medios.find(medio => medio.checked).value;
const claveSesion = app.dataset.contexto === '1-1' ? 'heladeria-pedido-v1' : `heladeria-pedido-${app.dataset.contexto}`;
const camposComprador = ['nombre', 'tipo', 'identificacion', 'correo', 'direccion', 'telefono'];
const permisos = new Set(JSON.parse(id('permisos-json').textContent));
const iconosMenu = {
  'Helado suave': 'helado', 'Bebidas calientes': 'taza', 'Bebidas frías': 'batido',
  Nevados: 'nevado', Postres: 'postre', Sándwiches: 'sandwich', Batidos: 'batido',
};

let productos = new Map(JSON.parse(id('catalogo-json').textContent).map(producto => [producto.id, producto]));
let insumos = new Map(JSON.parse(id('insumos-json').textContent).map(insumo => [insumo.id, insumo]));
let categoriaActiva = null;
let intento = null;
let cobroEnCurso = false;
let productoEditado = null;
let pedido = new Map();
let guardarToast;

function elemento(etiqueta, texto = '', clase = '') {
  const nodo = document.createElement(etiqueta);
  nodo.textContent = texto;
  if (clase) nodo.className = clase;
  return nodo;
}

function icono(nombre) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  const use = document.createElementNS(ns, 'use');
  svg.setAttribute('aria-hidden', 'true');
  use.setAttribute('href', `#i-${nombre}`);
  svg.append(use);
  return svg;
}

function boton(texto, clase, accion) {
  const nodo = elemento('button', texto, clase);
  nodo.type = 'button';
  nodo.addEventListener('click', accion);
  return nodo;
}

function centavos(valor) {
  const texto = valor.trim().replace(',', '.');
  if (!/^\d{1,7}(\.\d{1,2})?$/.test(texto)) return null;
  const [entero, parte = ''] = texto.split('.');
  return Number(entero) * 100 + Number(parte.padEnd(2, '0'));
}

function aviso(nodo, texto, tipo = 'success') {
  nodo.hidden = !texto;
  nodo.classList.toggle('error', tipo === 'error');
  nodo.textContent = texto;
}

function toast(mensaje) {
  const nodo = id('toast');
  clearTimeout(guardarToast);
  aviso(nodo, mensaje);
  guardarToast = setTimeout(() => { nodo.hidden = true; }, 4200);
}

const dialogoAutorizacion = id('autorizacion-modal');
const formularioAutorizacion = id('autorizacion-form');

// Pide el usuario y la clave o PIN de quien autoriza. Devuelve null si se cancela.
function pedirAutorizacion(mensaje) {
  return new Promise(resolver => {
    let credenciales = null;
    formularioAutorizacion.reset();
    id('autorizacion-motivo').textContent = mensaje;
    const enviar = evento => {
      evento.preventDefault();
      credenciales = { usuario: formularioAutorizacion.elements.usuario.value.trim(), clave: formularioAutorizacion.elements.clave.value };
      dialogoAutorizacion.close();
    };
    formularioAutorizacion.addEventListener('submit', enviar);
    dialogoAutorizacion.addEventListener('close', () => {
      formularioAutorizacion.removeEventListener('submit', enviar);
      formularioAutorizacion.reset();
      resolver(credenciales);
    }, { once: true });
    dialogoAutorizacion.showModal();
    formularioAutorizacion.elements.usuario.focus();
  });
}
for (const clave of ['cerrar-autorizacion', 'cancelar-autorizacion']) id(clave).addEventListener('click', () => dialogoAutorizacion.close());

async function solicitar(url, datos) {
  const esFormulario = datos instanceof FormData;
  const opciones = datos === undefined ? { headers: { Accept: 'application/json' } } : {
    method: 'POST',
    headers: { Accept: 'application/json', 'X-CSRFToken': cobro.elements.csrfmiddlewaretoken.value },
    body: esFormulario ? datos : JSON.stringify(datos),
  };
  if (datos !== undefined && !esFormulario) opciones.headers['Content-Type'] = 'application/json';
  const respuesta = await fetch(url, opciones);
  const resultado = await respuesta.json();
  if (respuesta.status === 401) {
    guardarPedido();
    const destino = resultado.sesion === 'clave' ? app.dataset.clave
      : `${app.dataset.ingreso}?${new URLSearchParams({ motivo: resultado.sesion || '', siguiente: location.pathname + location.hash })}`;
    location.assign(destino);
  }
  if (respuesta.status === 403 && resultado.autorizacion && datos !== undefined && !esFormulario) {
    const credenciales = await pedirAutorizacion(resultado.error);
    if (credenciales) return solicitar(url, { ...datos, autorizacion: credenciales });
  }
  if (!respuesta.ok) {
    const fallo = new Error(resultado.error || 'No se pudo completar la operación.');
    fallo.status = respuesta.status;
    throw fallo;
  }
  return resultado;
}

function restaurarPedido() {
  try {
    const sesion = JSON.parse(sessionStorage.getItem(claveSesion));
    if (!sesion) return;
    intento = sesion.intento;
    for (const [clave, valor] of sesion.pedido) {
      const datos = typeof valor === 'number' ? { producto: Number(clave), cantidad: valor } : valor;
      const producto = productos.get(datos.producto);
      const legadas = (datos.toppings || []).map(extra => producto?.grupos.flatMap(g => g.opciones).find(op => op.extra === extra)?.id).filter(Boolean);
      const linea = { ...lineaBase(datos.producto, datos.variante ?? null, datos.opciones || legadas, datos.cantidad_toppings ?? 0),
        cantidad: datos.cantidad };
      if (intento || lineaDisponible(linea)) pedido.set(claveLinea(linea), linea);
    }
    const medio = medios.find(medio => medio.value === sesion.pago);
    if (medio) medio.checked = true;
    id('recibido').value = sesion.recibido;
    if (intento?.comprador?.modo === 'datos') {
      id('comprador-modo').value = 'datos';
      for (const campo of camposComprador) id(`comprador-${campo}`).value = intento.comprador[campo] || '';
    }
  } catch {
    // La caja sigue disponible cuando el navegador bloquea el almacenamiento.
  }
}

function guardarPedido() {
  try {
    sessionStorage.setItem(claveSesion, JSON.stringify({ pedido: [...pedido], intento, pago: medioActual(), recibido: id('recibido').value }));
  } catch {
    // La sesión puede seguir operando en memoria.
  }
}

function ilustracion(producto, clase) {
  const nodo = elemento('span', '', clase);
  const dibujo = producto.tipo === 'topping' ? 'toppings' : iconosMenu[producto.categoria] || 'helado';
  nodo.setAttribute('aria-hidden', 'true');
  if (producto.foto) {
    const imagen = elemento('img');
    imagen.alt = '';
    imagen.width = 38;
    imagen.height = 38;
    imagen.loading = 'lazy';
    imagen.decoding = 'async';
    imagen.addEventListener('error', () => imagen.replaceWith(icono(dibujo)), { once: true });
    imagen.src = producto.foto;
    nodo.append(imagen);
  } else {
    nodo.append(icono(dibujo));
  }
  return nodo;
}

function coincide(producto, filtro) {
  return normalizar(`${producto.nombre} ${producto.categoria} ${producto.subcategoria || ''}`).includes(filtro);
}

function claveLinea(linea) {
  return `${linea.producto}:${linea.variante ?? ''}:${linea.opciones.join(',')}:${linea.cantidad_toppings}`;
}

function varianteLinea(linea) {
  return productos.get(linea.producto)?.variantes.find(v => linea.variante === null ? v.principal : v.id === linea.variante);
}

function lineaBase(producto, variante = null, opciones = [], cantidad_toppings = 0) {
  return { producto, variante, opciones: [...opciones].sort((a, b) => a - b), cantidad_toppings };
}

function lineaDisponible(linea) {
  const producto = productos.get(linea.producto);
  const variante = varianteLinea(linea);
  if (!producto?.activo || !producto.categoria_activa || producto.tipo === 'topping' || !variante || linea.opciones.length > 20) return false;
  const cantidad = linea.cantidad_toppings;
  if (!Number.isInteger(cantidad) || cantidad < 0 || cantidad > Number(toppingsCantidad.max)
      || (cantidad && !producto.precio_topping_adicional)) return false;
  let sabores = 0;
  let total = 0;
  for (const grupo of producto.grupos) {
    const elegidas = grupo.opciones.filter(opcion => linea.opciones.includes(opcion.id));
    if (elegidas.length < grupo.min || elegidas.length > grupo.max) return false;
    total += elegidas.length;
    if (grupo.tipo === 'reparto') sabores += elegidas.length;
  }
  return total === linea.opciones.length && (!variante.max_sabores || sabores <= variante.max_sabores);
}

function precioLinea(linea) {
  const variante = varianteLinea(linea);
  return (variante?.precio ?? productos.get(linea.producto)?.precio ?? 0) + extrasLinea(linea).reduce((suma, extra) => suma + extra.precio, 0);
}

function extrasLinea(linea) {
  const producto = productos.get(linea.producto);
  const variante = varianteLinea(linea);
  let incluidos = producto?.precio_topping_adicional ? 0 : variante?.incluidos || 0;
  const extras = [];
  for (const grupo of producto?.grupos || []) {
    const opciones = grupo.opciones.filter(opcion => linea.opciones.includes(opcion.id)).sort((a, b) => a.id - b.id);
    const reparto = grupo.tipo === 'reparto';
    const mils = Math.round((variante?.porcion || 0) * 1000);
    for (const [indice, opcion] of opciones.entries()) {
      let precio = opcion.precio;
      if (!reparto && incluidos) { precio = 0; incluidos--; }
      const cantidad = reparto ? (Math.floor(mils / opciones.length) + (indice < mils % opciones.length ? 1 : 0)) / 1000 : opcion.cantidad;
      const recetaExtra = reparto ? [] : productos.get(opcion.extra)?.receta || [];
      const receta = recetaExtra.length ? recetaExtra : opcion.insumo && cantidad ? [{ insumo: opcion.insumo, cantidad }] : [];
      extras.push({ ...opcion, precio, receta });
    }
  }
  if (producto?.precio_topping_adicional && Number.isInteger(linea.cantidad_toppings)) {
    const incluidos = Math.min(linea.cantidad_toppings, variante?.incluidos || 0);
    const adicionales = linea.cantidad_toppings - incluidos;
    if (incluidos > 0) extras.push({ nombre: plural(incluidos, 'topping incluido', 'toppings incluidos'), precio: 0, receta: [] });
    if (adicionales > 0) extras.push({ nombre: plural(adicionales, 'topping adicional', 'toppings adicionales'),
      precio: adicionales * producto.precio_topping_adicional, receta: [] });
  }
  return extras;
}

function descontarReceta(saldos, linea, cantidad) {
  const variante = varianteLinea(linea);
  const base = variante?.receta.length ? variante.receta : productos.get(linea.producto)?.receta || [];
  const recetas = base.concat(extrasLinea(linea).flatMap(extra => extra.receta));
  for (const ingrediente of recetas) {
    const disponible = saldos.get(ingrediente.insumo) ?? Math.round((insumos.get(ingrediente.insumo)?.existencia || 0) * 1000);
    saldos.set(ingrediente.insumo, disponible - Math.round(ingrediente.cantidad * 1000) * cantidad);
  }
}

function restantesPedido() {
  const saldos = new Map();
  if (!config.exigir_receta) return saldos;
  for (const linea of pedido.values()) descontarReceta(saldos, linea, linea.cantidad);
  return saldos;
}

function hayStock(linea, saldos = restantesPedido()) {
  if (!config.exigir_receta) return true;
  if (varianteLinea(linea)?.sin_receta) return false;
  const prueba = new Map(saldos);
  descontarReceta(prueba, linea, 1);
  return [...prueba.values()].every(saldo => saldo >= 0);
}

function requiereSeleccion(producto) {
  return producto.variantes.length > 1 || !producto.variantes.some(variante => variante.principal)
    || producto.grupos.length > 0 || Boolean(producto.precio_topping_adicional);
}

function actualizarBotonesCatalogo() {
  const saldos = restantesPedido();
  for (const tarjeta of id('productos').querySelectorAll('[data-producto]')) {
    const producto = productos.get(Number(tarjeta.dataset.producto));
    const base = lineaBase(producto.id);
    let cantidad = 0;
    for (const linea of pedido.values()) if (linea.producto === producto.id) cantidad += linea.cantidad;
    const disponible = producto.variantes.some(variante => hayStock(lineaBase(producto.id, variante.id), saldos));
    tarjeta.querySelector('.product-select').disabled = Boolean(intento) || !producto.activo
      || (requiereSeleccion(producto) ? !disponible : !hayStock(base, saldos) || pedido.get(claveLinea(base))?.cantidad >= 99);
    tarjeta.querySelector('.in-order').hidden = !cantidad;
    tarjeta.querySelector('.in-order').textContent = cantidad;
  }
}

function cambiarCantidad(clave, cambio, linea = pedido.get(clave)) {
  if (intento) return;
  const cantidad = (pedido.get(clave)?.cantidad || 0) + cambio;
  if (cantidad && !pedido.has(clave) && pedido.size >= 30) {
    aviso(id('estado'), 'La orden admite hasta 30 líneas.', 'error');
    return false;
  }
  if (cantidad > 99) return false;
  if (cambio > 0 && (!lineaDisponible(linea) || !hayStock(linea))) {
    aviso(id('estado'), 'El inventario no alcanza para agregar esta porción.', 'error');
    return false;
  }
  if (cantidad > 0) pedido.set(clave, { ...linea, cantidad });
  else pedido.delete(clave);
  aviso(id('estado'), '');
  id('ride').hidden = true;
  actualizarBotonesCatalogo();
  renderizarPedido();
  guardarPedido();
  return true;
}

function agregarProducto(linea) {
  return cambiarCantidad(claveLinea(linea), 1, linea);
}

function productosDelMenu() {
  return [...productos.values()].filter(p => p.visible_en_menu && p.categoria_activa && p.tipo !== 'topping'
    && (p.activo || p.precio === 0));
}

function renderizarCategorias() {
  const categorias = [...new Set(productosDelMenu().map(p => p.categoria))];
  if (!categorias.includes(categoriaActiva)) categoriaActiva = null;
  id('categorias').replaceChildren(...[null, ...categorias].map(categoria => {
    const nodo = boton(categoria || 'Todos', 'chip', () => {
      categoriaActiva = categoria;
      for (const item of id('categorias').children) item.setAttribute('aria-pressed', item === nodo);
      renderizarCatalogo();
    });
    nodo.prepend(icono(iconosMenu[categoria] || 'grid'));
    nodo.setAttribute('aria-pressed', categoria === categoriaActiva);
    return nodo;
  }));
}

function renderizarCatalogo() {
  const filtro = normalizar(id('busqueda').value.trim());
  const visibles = productosDelMenu().filter(p => (!categoriaActiva || p.categoria === categoriaActiva) && coincide(p, filtro));
  id('catalogo-cuenta').textContent = plural(visibles.length, 'producto', 'productos');
  const secciones = new Map();
  for (const producto of visibles) {
    const mostrarCategoria = !categoriaActiva && producto.categoria !== producto.nombre;
    const titulo = [mostrarCategoria ? producto.categoria : '', producto.subcategoria].filter(Boolean).join(' · ');
    if (!secciones.has(titulo)) {
      const seccion = elemento('section', '', 'menu-seccion');
      const grilla = elemento('div', '', 'product-grid');
      if (titulo) seccion.append(elemento('h3', titulo));
      seccion.append(grilla);
      secciones.set(titulo, { seccion, grilla });
    }
    const tarjeta = elemento('article', '', 'product-card');
    const seleccion = requiereSeleccion(producto);
    const pendiente = !producto.activo && producto.precio === 0;
    const agotado = !pendiente && !producto.variantes.some(variante => hayStock(lineaBase(producto.id, variante.id), new Map()));
    const sinReceta = producto.variantes.length > 0 && producto.variantes.every(variante => variante.sin_receta);
    const base = producto.variantes.length ? Math.min(...producto.variantes.map(v => v.precio)) : producto.precio;
    const precio = pendiente ? 'Precio pendiente' : sinReceta ? 'Sin receta' : agotado ? 'Sin inventario'
      : `${producto.variantes.length > 1 ? 'Desde ' : ''}${usd(base)}`;
    const seleccionar = boton('', 'product-select', () => seleccion ? abrirToppings(producto) : agregarProducto(lineaBase(producto.id)));
    tarjeta.dataset.producto = producto.id;
    const accion = seleccion ? 'Elegir' : 'Agregar';
    seleccionar.setAttribute('aria-label', `${pendiente || agotado ? '' : accion + ' '}${producto.nombre}, ${precio}`);
    const pie = elemento('span', '', 'product-pie');
    const indicador = elemento('span', '', 'in-order');
    indicador.hidden = true;
    pie.append(elemento('span', precio, `product-price${pendiente || agotado ? ' sin-precio' : ''}`), indicador);
    if (!pendiente && !agotado) {
      const acceso = elemento('span', '', 'product-add');
      acceso.setAttribute('aria-hidden', 'true');
      acceso.append(icono(seleccion ? 'derecha' : 'plus'));
      pie.append(acceso);
    }
    const detalle = elemento('span', '', 'product-detail');
    detalle.append(elemento('strong', producto.nombre, 'product-name'), pie);
    seleccionar.append(ilustracion(producto, 'thumbnail product-thumbnail'), detalle);
    tarjeta.append(seleccionar);
    secciones.get(titulo).grilla.append(tarjeta);
  }
  id('productos').replaceChildren(...(secciones.size ? [...secciones.values()].map(({ seccion }) => seccion)
    : [elemento('p', 'No hay productos que coincidan con la búsqueda.', 'empty-results')]));
  actualizarBotonesCatalogo();
}

function subtotalPedido() {
  let total = 0;
  for (const linea of pedido.values()) total += precioLinea(linea) * linea.cantidad;
  return total;
}

function importeCampo(campo) {
  return campo.value.trim() ? centavos(campo.value) : 0;
}

function valoresCobro() {
  const subtotal = subtotalPedido();
  const descuento = importeCampo(id('venta-descuento'));
  const propina = importeCampo(id('venta-propina'));
  const importesValidos = descuento !== null && descuento <= subtotal && propina !== null;
  const total = intento?.total ?? (importesValidos ? subtotal - descuento + propina : subtotal);
  // Cada venta se cobra con un solo medio de pago: el negocio no divide pagos.
  const tarjeta = TARJETAS.includes(medioActual());
  const referencia = tarjeta ? id('tarjeta-autorizacion').value.trim().toUpperCase() : id('pago-referencia').value;
  const pagos = [{ forma: medioActual(), valor: total, referencia }];
  const efectivo = pagos.find(pago => pago.forma === 'efectivo')?.valor;
  const textoRecibido = id('recibido').value.trim();
  const recibido = efectivo == null ? null : textoRecibido ? centavos(textoRecibido) : efectivo;
  const efectivoValido = efectivo == null || (recibido !== null && recibido >= efectivo);
  return { total, descuento, propina, importesValidos, pagos, efectivo, recibido, efectivoValido, textoRecibido };
}

function tipoComprador() {
  return id('comprador-modo').value;
}

function datosComprador() {
  if (tipoComprador() === 'final') return { modo: 'final' };
  return { modo: 'datos', ...Object.fromEntries(camposComprador.map(campo => [campo, id(`comprador-${campo}`).value])) };
}

// Autocompletado del comprador: al completar la cédula o el RUC se cargan los datos guardados del cliente.
const camposFicha = ['nombre', 'correo', 'direccion', 'telefono'];
const patronesIdentificacion = { '04': /^\d{13}$/, '05': /^\d{10}$/, '06': /^[A-Za-z0-9]{5,20}$/ };
let clienteBuscado = null;
let clienteAutocompletado = null;
let consultaCliente = 0;

function identificacionCompleta() {
  const valor = id('comprador-identificacion').value.trim();
  return patronesIdentificacion[id('comprador-tipo').value]?.test(valor) ? valor : '';
}

function reiniciarBusquedaCliente() {
  consultaCliente += 1;
  clienteBuscado = null;
  clienteAutocompletado = null;
  id('comprador-estado').textContent = '';
}

function olvidarClienteCargado() {
  if (!clienteAutocompletado) return;
  for (const campo of camposFicha) id(`comprador-${campo}`).value = '';
  reiniciarBusquedaCliente();
}

async function buscarCliente(alSalir = false) {
  const numero = identificacionCompleta();
  const tipo = id('comprador-tipo').value;
  if (numero !== clienteAutocompletado) olvidarClienteCargado();
  // El pasaporte no tiene longitud fija: se busca al salir del campo.
  if (!numero || numero === clienteBuscado || (tipo === '06' && !alSalir)) return;
  clienteBuscado = numero;
  const solicitud = ++consultaCliente;
  const estado = id('comprador-estado');
  estado.textContent = 'Buscando cliente…';
  try {
    const { cliente } = await solicitar(`${app.dataset.clientes}?${new URLSearchParams({ tipo, identificacion: numero })}`);
    if (solicitud !== consultaCliente) return;
    if (cliente) {
      id('comprador-tipo').value = cliente.tipo;
      for (const campo of camposFicha) id(`comprador-${campo}`).value = cliente[campo] || '';
      if (cliente.direccion || cliente.telefono) id('comprador-extra').open = true;
      clienteAutocompletado = numero;
      estado.textContent = 'Cliente registrado: datos cargados. Si corriges algo, se actualiza su ficha.';
    } else {
      estado.textContent = 'Cliente nuevo: completa sus datos y quedarán guardados para la próxima compra.';
      id('comprador-nombre').focus();
    }
    renderizarPago();
    guardarPedido();
  } catch (fallo) {
    if (solicitud !== consultaCliente) return;
    clienteBuscado = null;
    estado.textContent = [400, 429].includes(fallo.status) ? fallo.message : 'No se pudo buscar el cliente. Escribe sus datos.';
  }
}

id('comprador-identificacion').addEventListener('input', () => buscarCliente());
id('comprador-identificacion').addEventListener('change', () => buscarCliente(true));
id('comprador-tipo').addEventListener('change', () => { olvidarClienteCargado(); clienteBuscado = null; buscarCliente(true); });
id('comprador-modo').addEventListener('change', reiniciarBusquedaCliente);

function renderizarPago() {
  const cobrado = valoresCobro();
  const bloqueado = Boolean(intento);
  const { efectivo, recibido, efectivoValido, importesValidos, textoRecibido, total } = cobrado;
  const campo = id('recibido');
  const stockAgotado = !intento && [...restantesPedido().values()].some(saldo => saldo < 0);
  const cajaCerrada = app.dataset.cajaEstado !== 'abierta';
  const avisoCaja = id('caja-cerrada');
  avisoCaja.hidden = !cajaCerrada;
  avisoCaja.querySelector('span').textContent = app.dataset.cajaEstado === 'pendiente' ? 'Cierra el turno anterior antes de cobrar hoy.' : 'La caja está cerrada.';
  const conTarjeta = TARJETAS.includes(medioActual());
  id('referencia-simple').hidden = medioActual() === 'efectivo' || conTarjeta;
  id('tarjeta-campo').hidden = !conTarjeta;
  id('tarjeta-ayuda').hidden = !conTarjeta;
  const autorizacion = id('tarjeta-autorizacion');
  autorizacion.disabled = bloqueado || !conTarjeta;
  autorizacion.required = conTarjeta;
  const autorizacionValida = !conTarjeta || /^[A-Z0-9]{4,12}$/.test(autorizacion.value.trim().toUpperCase());
  autorizacion.setCustomValidity(autorizacionValida ? '' : 'Ingresa de 4 a 12 letras o números, sin espacios.');
  id('efectivo').hidden = efectivo == null || !pedido.size;
  for (const medio of medios) medio.disabled = bloqueado;
  for (const entrada of id('pago-opciones').querySelectorAll('input')) entrada.disabled = bloqueado;
  const conDatos = tipoComprador() === 'datos';
  id('comprador-modo').disabled = bloqueado;
  id('comprador-datos').hidden = !conDatos;
  for (const clave of camposComprador) {
    const campoCliente = id(`comprador-${clave}`);
    campoCliente.disabled = bloqueado || !conDatos;
    campoCliente.required = conDatos && ['nombre', 'tipo', 'identificacion'].includes(clave);
  }
  const identificacion = id('comprador-identificacion');
  const tipoId = id('comprador-tipo').value;
  const digitos = tipoId === '04' ? 13 : tipoId === '05' ? 10 : 0;
  identificacion.inputMode = digitos ? 'numeric' : 'text';
  identificacion.setCustomValidity(conDatos && digitos && identificacion.value && !new RegExp(`^\\d{${digitos}}$`).test(identificacion.value.trim()) ? `Ingresa ${digitos} dígitos.` : '');
  campo.disabled = bloqueado;
  id('exacto').disabled = bloqueado;
  campo.setAttribute('aria-invalid', !efectivoValido);
  const cambio = id('cambio');
  cambio.textContent = !textoRecibido ? 'Si queda vacío, se registra el monto exacto.' : efectivoValido
    ? `Cambio ${usd(recibido - efectivo)}` : recibido === null ? 'Ingresa un monto válido.' : `Faltan ${usd(efectivo - recibido)}`;
  cambio.classList.toggle('invalid', !efectivoValido);
  id('venta-descuento').setAttribute('aria-invalid', !importesValidos);
  id('total').textContent = usd(total);
  id('ver-orden').querySelector('strong').textContent = usd(total);
  id('stock-pedido-aviso').hidden = !stockAgotado;
  // El SRI no admite facturas a consumidor final por más de 50 USD.
  const excedeFinal = !intento && !conDatos && total > 5000;
  id('limite-consumidor-final').hidden = !excedeFinal;
  botonCobrar.disabled = cobroEnCurso || !pedido.size || stockAgotado || excedeFinal || (!intento && !autorizacionValida) || (!intento && (cajaCerrada || !efectivoValido || !importesValidos));
  botonCobrar.querySelector('span').textContent = cobroEnCurso ? 'Registrando venta…' : intento ? 'Reintentar el mismo cobro' : 'Registrar cobro';
}

function renderizarPedido() {
  const contenedor = id('lineas');
  const foco = document.activeElement?.dataset.control;
  let unidades = 0;
  const filas = [];
  const saldos = restantesPedido();
  for (const [clave, linea] of pedido) {
    const { cantidad } = linea;
    const producto = productos.get(linea.producto);
    unidades += cantidad;
    const fila = elemento('div', '', 'cart-line');
    const texto = elemento('div', '', 'cart-item');
    const variante = varianteLinea(linea);
    const verPresentacion = variante && (!variante.principal || producto.variantes.length > 1);
    const nombre = producto ? producto.nombre + (verPresentacion ? ` · ${variante.nombre}` : '') : 'Producto del pedido';
    texto.append(elemento('strong', nombre));
    const extras = extrasLinea(linea).map(extra => extra.nombre).join(', ');
    if (extras) texto.append(elemento('small', `+ ${extras}`, 'cart-extras'));
    texto.append(elemento('small', usd(precioLinea(linea) * cantidad)));
    const controles = elemento('div', '', 'quantity');
    for (const [cambio, etiqueta] of [[-1, 'menos'], [1, 'plus']]) {
      if (cambio > 0) controles.append(elemento('span', String(cantidad)));
      const control = boton('', '', () => cambiarCantidad(clave, cambio));
      control.dataset.control = `${clave}-${etiqueta}`;
      control.setAttribute('aria-label', `${cambio < 0 ? 'Quitar' : 'Agregar'} una unidad de ${nombre}${extras ? ` con ${extras}` : ''}`);
      control.disabled = Boolean(intento) || (cambio > 0 && (cantidad >= 99 || !hayStock(linea, saldos)));
      control.append(icono(etiqueta));
      controles.append(control);
    }
    fila.append(producto ? ilustracion(producto, 'thumbnail') : elemento('span'), texto, controles);
    filas.push(fila);
  }
  if (!filas.length) {
    const vacio = elemento('div', '', 'cart-empty');
    const dibujo = elemento('span');
    dibujo.append(icono('bolsa'));
    vacio.append(dibujo, elemento('strong', 'Tu orden está vacía'), elemento('p', 'Agrega productos desde el catálogo.'));
    filas.push(vacio);
  }
  contenedor.replaceChildren(...filas);
  if (foco) {
    const control = [...contenedor.querySelectorAll('button')].find(nodo => nodo.dataset.control === foco);
    (control && !control.disabled ? control : panelOrden.open ? id('cerrar-orden') : id('busqueda')).focus({ preventScroll: true });
  }
  id('pedido-cuenta').textContent = plural(unidades, 'artículo', 'artículos');
  const cantidad = id('orden-acceso-cantidad');
  cantidad.hidden = !unidades;
  cantidad.textContent = plural(unidades, 'artículo', 'artículos');
  id('orden-acceso-texto').textContent = id('ride').hidden ? 'Ver orden' : 'Ver comprobante';
  accesoOrden.hidden = !ordenDesplegable.matches;
  id('limpiar').disabled = Boolean(intento) || !pedido.size;
  renderizarPago();
}

function limpiarPedido() {
  pedido.clear();
  cobro.reset();
  reiniciarBusquedaCliente();
  medios.find(medio => medio.value === config.pago_predeterminado).checked = true;
}

function sincronizarCatalogo(nuevos, existencias = [...insumos.values()]) {
  productos = new Map(nuevos.map(p => [p.id, p]));
  insumos = new Map(existencias.map(insumo => [insumo.id, insumo]));
  if (!intento) {
    for (const [clave, linea] of pedido) if (!lineaDisponible(linea)) pedido.delete(clave);
  }
  renderizarCategorias();
  renderizarCatalogo();
  renderizarPedido();
  renderizarAdmin();
  guardarPedido();
}

async function refrescarCatalogo() {
  const datos = await solicitar(app.dataset.catalogo);
  app.dataset.cajaEstado = datos.estado_caja;
  sincronizarCatalogo(datos.productos, datos.insumos);
}

function crearToken() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  return Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('')
    .replace(/^(\w{8})(\w{4})(\w{4})(\w{4})(\w{12})$/, '$1-$2-$3-$4-$5');
}

cobro.addEventListener('submit', async evento => {
  evento.preventDefault();
  if (botonCobrar.disabled) return;
  const pago = medioActual();
  const { total, descuento, propina, pagos, recibido } = valoresCobro();
  intento ??= { token: crearToken(), pago, pedido: [...pedido.values()], total, recibido, pagos, descuento, propina, comprador: datosComprador() };
  cobroEnCurso = true;
  guardarPedido();
  actualizarBotonesCatalogo();
  renderizarPedido();
  id('ride').hidden = true;
  aviso(id('estado'), '');
  try {
    const venta = await solicitar(cobro.action, intento);
    intento = null;
    limpiarPedido();
    aviso(id('estado'), `Venta #${venta.folio} registrada por ${usd(venta.total)}.${venta.cambio > 0 ? ` Cambio ${usd(venta.cambio)}.` : ''}`);
    id('ride').href = venta.ride;
    id('ride').hidden = false;
    if (location.hash === '#historial') cargarHistorial();
    refrescarCatalogo().catch(() => {});
    if (location.hash === '#inventario') cargarInventario();
  } catch (fallo) {
    if ([400, 403, 409].includes(fallo.status)) {
      intento = null;
      let mensaje = fallo.message;
      if (fallo.status === 409) {
        try {
          await refrescarCatalogo();
        } catch {
          mensaje += ' Recarga la página para actualizar el catálogo.';
        }
      }
      aviso(id('estado'), mensaje, 'error');
    } else {
      aviso(id('estado'), 'No se confirmó la venta. Reintenta el mismo cobro para evitar duplicados.', 'error');
    }
  } finally {
    cobroEnCurso = false;
    guardarPedido();
    actualizarBotonesCatalogo();
    renderizarPedido();
    if (!id('module-venta').hidden && (!ordenDesplegable.matches || panelOrden.open)) {
      const comprobante = id('ride');
      const resultado = comprobante.hidden ? id('estado') : comprobante;
      if (!resultado.hidden) resultado.scrollIntoView({ block: 'nearest' });
      if (!comprobante.hidden) comprobante.focus({ preventScroll: true });
    }
  }
});

id('busqueda').addEventListener('input', renderizarCatalogo);
accesoOrden.addEventListener('click', () => {
  if (!ordenDesplegable.matches || panelOrden.open) return;
  panelOrden.append(orden);
  panelOrden.showModal();
  accesoOrden.setAttribute('aria-expanded', 'true');
  id('cerrar-orden').focus({ preventScroll: true });
  if (!id('ride').hidden) id('ride').scrollIntoView({ block: 'nearest' });
});
id('cerrar-orden').addEventListener('click', () => panelOrden.close());
panelOrden.addEventListener('close', () => {
  if (panelOrden.open) return;
  id('orden-origen').after(orden);
  accesoOrden.setAttribute('aria-expanded', 'false');
  if (ordenDesplegable.matches && !id('module-venta').hidden) accesoOrden.focus({ preventScroll: true });
});
ordenDesplegable.addEventListener('change', () => {
  if (!ordenDesplegable.matches && panelOrden.open) panelOrden.close();
  accesoOrden.hidden = !ordenDesplegable.matches;
});
cobro.addEventListener('input', () => { renderizarPago(); guardarPedido(); });
id('exacto').addEventListener('click', () => {
  id('recibido').value = decimal(valoresCobro().efectivo ?? 0);
  renderizarPago();
  guardarPedido();
});
id('limpiar').addEventListener('click', () => {
  limpiarPedido();
  aviso(id('estado'), '');
  id('ride').hidden = true;
  actualizarBotonesCatalogo();
  renderizarPedido();
  guardarPedido();
});

function filaMensaje(columnas, mensaje) {
  const fila = elemento('tr');
  const celda = elemento('td', mensaje, 'table-empty');
  celda.colSpan = columnas;
  fila.append(celda);
  return fila;
}

const toppingsModal = id('toppings-modal');
const toppingsForm = id('toppings-form');
const varianteSelect = id('variante-seleccion');
const toppingsCantidad = id('toppings-cantidad');
let heladoPersonalizado;
let cantidadToppingsEditada;

function personalizacionActual() {
  const opciones = [...id('toppings-lista').querySelectorAll('input:checked')].map(campo => Number(campo.value));
  const varianteId = Number(varianteSelect.querySelector('input:checked')?.value);
  const elegida = heladoPersonalizado.variantes.find(v => v.id === varianteId);
  return lineaBase(heladoPersonalizado.id, elegida?.principal ? null : elegida?.id, opciones,
    heladoPersonalizado.precio_topping_adicional ? toppingsCantidad.valueAsNumber : 0);
}

function actualizarToppings() {
  const linea = personalizacionActual();
  const saldos = restantesPedido();
  const incluidos = varianteLinea(linea)?.incluidos || 0;
  const precioAdicional = heladoPersonalizado.precio_topping_adicional;
  id('toppings-incluidos').hidden = !incluidos || Boolean(precioAdicional);
  id('toppings-incluidos').textContent = plural(incluidos, 'opción incluida', 'opciones incluidas');
  if (precioAdicional) {
    const cantidad = linea.cantidad_toppings;
    const adicionales = Math.max(0, cantidad - incluidos);
    id('toppings-menos').disabled = cantidad === 0;
    id('toppings-mas').disabled = cantidad >= Number(toppingsCantidad.max);
    id('toppings-precio').textContent = `Hasta ${plural(incluidos, 'topping incluido', 'toppings incluidos')}. Cada adicional cuesta ${usd(precioAdicional)}.`;
    id('toppings-recargo').hidden = !(adicionales > 0) || !toppingsCantidad.validity.valid;
    id('toppings-recargo').textContent = adicionales > 0 ? `${plural(adicionales, 'adicional', 'adicionales')} · +${usd(adicionales * precioAdicional)}` : '';
  }
  for (const grupo of id('toppings-lista').querySelectorAll('fieldset')) {
    const marcados = grupo.querySelectorAll('input:checked').length;
    for (const campo of grupo.querySelectorAll('input')) {
      const clave = Number(campo.value);
      const propuesta = campo.checked ? linea : { ...linea, opciones: [...linea.opciones, clave] };
      campo.disabled = !campo.checked && (linea.opciones.length >= 20 || marcados >= Number(grupo.dataset.max) || !hayStock(propuesta, saldos));
      const extra = extrasLinea(propuesta).find(opcion => opcion.id === clave);
      if (extra) campo.parentElement.querySelector('strong').textContent = extra.precio ? `+${usd(extra.precio)}` : 'Incluido';
    }
  }
  id('toppings-total').textContent = usd(precioLinea(linea));
  toppingsForm.querySelector('[type=submit]').disabled = !lineaDisponible(linea) || !hayStock(linea, saldos);
}

function abrirToppings(producto) {
  heladoPersonalizado = producto;
  id('toppings-titulo').textContent = producto.nombre;
  const saldos = restantesPedido();
  const disponibles = producto.variantes.filter(v => hayStock(lineaBase(producto.id, v.id), saldos));
  const inicial = disponibles.find(v => v.principal) || disponibles[0];
  const contarToppings = Boolean(producto.precio_topping_adicional);
  id('toppings-cantidad-campo').hidden = !contarToppings;
  toppingsCantidad.disabled = !contarToppings;
  toppingsCantidad.value = contarToppings ? inicial?.incluidos || 0 : 0;
  cantidadToppingsEditada = false;
  varianteSelect.replaceChildren(...producto.variantes.map(variante => {
    const opcion = elemento('label', '', 'presentacion');
    const campo = elemento('input');
    campo.type = 'radio';
    campo.name = 'presentacion';
    campo.value = variante.id;
    campo.checked = variante === inicial;
    campo.disabled = !disponibles.includes(variante);
    opcion.append(campo, elemento('span', variante.nombre), elemento('strong', campo.disabled ? 'Agotado' : usd(variante.precio)));
    return opcion;
  }));
  id('variante-campo').hidden = producto.variantes.length <= 1;
  const grupos = producto.grupos.map(grupo => {
    const filaGrupo = elemento('fieldset', '', 'toppings-field');
    filaGrupo.dataset.max = grupo.max;
    const limite = grupo.min === grupo.max ? ` · elige ${grupo.min}`
      : grupo.min ? ` · elige de ${grupo.min} a ${grupo.max}` : ` · hasta ${grupo.max}`;
    filaGrupo.append(elemento('legend', grupo.nombre + limite));
    for (const extra of grupo.opciones) {
      const fila = elemento('label', '', 'topping-option');
      const campo = elemento('input');
      campo.type = 'checkbox';
      campo.value = extra.id;
      fila.append(campo, elemento('span', extra.nombre), elemento('strong', extra.precio ? `+${usd(extra.precio)}` : 'Incluido'));
      filaGrupo.append(fila);
    }
    return filaGrupo;
  });
  id('toppings-lista').replaceChildren(...grupos);
  aviso(id('toppings-estado'), '');
  actualizarToppings();
  toppingsModal.showModal();
}

for (const clave of ['cerrar-toppings', 'cancelar-toppings']) id(clave).addEventListener('click', () => toppingsModal.close());
toppingsCantidad.addEventListener('input', () => {
  cantidadToppingsEditada = true;
  actualizarToppings();
});
for (const [clave, cambio] of [['toppings-menos', -1], ['toppings-mas', 1]]) {
  id(clave).addEventListener('click', () => {
    const cantidad = Math.trunc(toppingsCantidad.valueAsNumber || 0) + cambio;
    toppingsCantidad.value = Math.min(Number(toppingsCantidad.max), Math.max(0, cantidad));
    cantidadToppingsEditada = true;
    actualizarToppings();
  });
}
varianteSelect.addEventListener('change', () => {
  if (heladoPersonalizado.precio_topping_adicional && !cantidadToppingsEditada) {
    toppingsCantidad.value = varianteLinea(personalizacionActual())?.incluidos || 0;
  }
});
toppingsForm.addEventListener('change', actualizarToppings);
toppingsForm.addEventListener('submit', evento => {
  evento.preventDefault();
  if (agregarProducto(personalizacionActual())) toppingsModal.close();
  else aviso(id('toppings-estado'), 'No fue posible agregar otra porción con esta selección.', 'error');
});

// Porciones que alcanzan con el inventario actual para cada tamaño (incluye el empaque del tamaño).
function porcionesVariante(variante) {
  if (!variante.receta.length) return null;
  return Math.min(...variante.receta.map(ingrediente => Math.floor((insumos.get(ingrediente.insumo)?.existencia || 0) / ingrediente.cantidad)));
}

function porcionesDisponibles(producto) {
  const valores = producto.variantes.map(porcionesVariante).filter(valor => valor !== null);
  return valores.length ? Math.max(...valores) : null;
}

function textoPorciones(producto) {
  if (producto.variantes.every(variante => !variante.receta.length)) return 'Sin receta';
  if (producto.variantes.length === 1) return String(porcionesVariante(producto.variantes[0]) ?? 'Sin receta');
  return producto.variantes.map(variante => `${variante.nombre.charAt(0)} ${porcionesVariante(variante) ?? '—'}`).join(' · ');
}

function renderizarAdmin() {
  const filtro = normalizar(id('buscar-admin').value.trim());
  const visibles = [...productos.values()].filter(p => coincide(p, filtro));
  id('admin-cuenta').textContent = plural(visibles.length, 'producto', 'productos');
  const filas = visibles.map(producto => {
    const fila = elemento('tr');
    const nombre = elemento('th');
    nombre.scope = 'row';
    const productoCelda = elemento('span', '', 'table-product');
    productoCelda.append(ilustracion(producto, 'thumbnail'), elemento('span', producto.nombre));
    nombre.append(productoCelda);
    const disponibilidad = elemento('td');
    const estado = elemento('div', '', 'estado-producto');
    const porciones = porcionesDisponibles(producto);
    const sinReceta = porciones === null;
    const textoEstado = !producto.activo ? (producto.precio ? 'Inactivo' : 'Precio pendiente')
      : producto.tipo === 'topping' ? 'Como extra' : !producto.visible_en_menu ? 'Fuera del menú'
        : sinReceta ? 'Sin receta' : porciones === 0 ? 'Sin inventario' : 'Disponible';
    estado.append(elemento('span', textoEstado, `pill${textoEstado === 'Disponible' ? ' available' : ['Sin inventario', 'Sin receta'].includes(textoEstado) ? ' low' : ''}`));
    if (producto.variantes.some(variante => variante.receta.length && !variante.confirmada)) {
      estado.append(elemento('small', 'Medidas estimadas'));
    }
    disponibilidad.append(estado);
    const accion = elemento('td', '', 'table-action');
    const editar = boton('Editar', 'secondary', () => abrirProducto(producto));
    editar.setAttribute('aria-label', `Editar ${producto.nombre}`);
    const receta = elemento('a', 'Receta', 'secondary');
    receta.href = producto.recetas_url;
    receta.setAttribute('aria-label', `Receta y medidas de ${producto.nombre}`);
    accion.append(editar, receta);
    fila.append(nombre, elemento('td', producto.categoria), elemento('td', producto.precio ? usd(producto.precio) : '—'), disponibilidad,
      elemento('td', textoPorciones(producto)), accion);
    return fila;
  });
  id('tabla-productos').replaceChildren(...(filas.length ? filas : [filaMensaje(6, 'No se encontraron productos.')]));
}

const dialogo = id('producto-modal');
const formularioProducto = id('producto-form');
let vistaFotoUrl;

function actualizarVistaFoto() {
  if (vistaFotoUrl) URL.revokeObjectURL(vistaFotoUrl);
  const archivo = formularioProducto.elements.foto.files[0];
  vistaFotoUrl = archivo ? URL.createObjectURL(archivo) : undefined;
  id('producto-foto-vista').replaceChildren(ilustracion({
    ...productoEditado, foto: vistaFotoUrl || productoEditado?.foto,
  }, 'thumbnail'));
}

async function fotoParaEnviar(archivo) {
  if (archivo.type !== 'image/webp' && !/\.webp$/i.test(archivo.name)) return archivo;
  const imagen = await createImageBitmap(archivo).catch(() => null);
  if (!imagen) return archivo;
  const escala = Math.min(1, 192 / Math.max(imagen.width, imagen.height));
  const lienzo = elemento('canvas');
  lienzo.width = Math.max(1, Math.round(imagen.width * escala));
  lienzo.height = Math.max(1, Math.round(imagen.height * escala));
  const contexto = lienzo.getContext('2d');
  contexto.fillStyle = '#fff8f1';
  contexto.fillRect(0, 0, lienzo.width, lienzo.height);
  contexto.drawImage(imagen, 0, 0, lienzo.width, lienzo.height);
  imagen.close();
  return await new Promise(resolver => lienzo.toBlob(resolver, 'image/jpeg', .9)) || archivo;
}

function abrirProducto(producto) {
  productoEditado = producto;
  id('producto-titulo').textContent = producto ? 'Editar producto' : 'Nuevo producto';
  const campos = formularioProducto.elements;
  campos.nombre.value = producto?.nombre || '';
  campos.categoria.value = producto?.categoria || '';
  campos.subcategoria.value = producto?.subcategoria || '';
  campos.precio.value = producto ? decimal(producto.precio) : '';
  campos.foto.value = '';
  actualizarVistaFoto();
  campos.codigo.value = producto?.codigo || '';
  campos.tarifa.value = producto?.tarifa || '';
  campos.activo.checked = producto?.activo ?? true;
  campos.visible_en_menu.checked = producto?.visible_en_menu ?? true;
  campos.tipo.value = producto?.tipo || 'regular';
  const enlaceReceta = id('producto-receta');
  enlaceReceta.hidden = !producto;
  if (producto) enlaceReceta.href = producto.recetas_url;
  const categorias = [...new Set([...productos.values()].map(p => p.categoria))];
  id('opciones-categoria').replaceChildren(...categorias.map(categoria => new Option(categoria, categoria)));
  aviso(id('producto-estado'), '');
  dialogo.showModal();
}

id('nuevo-producto').addEventListener('click', () => abrirProducto(null));
id('buscar-admin').addEventListener('input', renderizarAdmin);
for (const clave of ['cerrar-producto', 'cancelar-producto']) id(clave).addEventListener('click', () => dialogo.close());
formularioProducto.elements.foto.addEventListener('change', actualizarVistaFoto);
dialogo.addEventListener('close', () => {
  if (dialogo.open || !vistaFotoUrl) return;
  URL.revokeObjectURL(vistaFotoUrl);
  vistaFotoUrl = undefined;
});
formularioProducto.addEventListener('submit', async evento => {
  evento.preventDefault();
  const campos = formularioProducto.elements;
  const precio = centavos(campos.precio.value);
  const actual = productoEditado;
  if (precio === null || precio > 99999 || (precio === 0 && (actual?.precio !== 0 || campos.activo.checked))) {
    aviso(id('producto-estado'), 'Ingresa un precio entre $0,01 y $999,99.', 'error');
    campos.precio.focus();
    return;
  }
  const archivo = campos.foto.files[0];
  if (archivo && archivo.size > 8 * 1024 * 1024) {
    aviso(id('producto-estado'), 'Elige una foto de hasta 8 MB.', 'error');
    campos.foto.focus();
    return;
  }
  const guardar = formularioProducto.querySelector('[type=submit]');
  guardar.disabled = true;
  try {
    const datos = {
      nombre: campos.nombre.value, categoria: campos.categoria.value, precio, activo: campos.activo.checked,
      subcategoria: campos.subcategoria.value, visible_en_menu: campos.visible_en_menu.checked,
      tipo: campos.tipo.value, codigo: campos.codigo.value, tarifa: campos.tarifa.value,
    };
    let cuerpo = datos;
    if (archivo) {
      cuerpo = new FormData();
      cuerpo.set('producto', JSON.stringify(datos));
      cuerpo.set('foto', await fotoParaEnviar(archivo), 'foto-producto');
    }
    const producto = await solicitar(actual?.url || app.dataset.catalogo, cuerpo);
    productos.set(producto.id, producto);
    sincronizarCatalogo([...productos.values()]);
    refrescarCatalogo().catch(() => {});
    dialogo.close();
    id('nuevo-producto').focus({ preventScroll: true });
    toast(actual ? 'Producto actualizado.' : 'Producto creado.');
  } catch (fallo) {
    aviso(id('producto-estado'), [400, 403].includes(fallo.status) ? fallo.message : 'No se pudo guardar el producto. Intenta de nuevo.', 'error');
  } finally {
    guardar.disabled = false;
  }
});

const numeroEntero = new Intl.NumberFormat('es-EC', { maximumFractionDigits: 3 });
const medida = (cantidad, unidad) => `${numeroEntero.format(cantidad)} ${unidad}`;
const stockBajo = insumo => insumo.existencia <= insumo.minimo;
const tienePresentacion = insumo => Boolean(insumo?.presentacion && insumo.contenido > 0);
const enPresentaciones = (cantidad, insumo) => `${numeroEntero.format(Math.round(cantidad / insumo.contenido * 10) / 10)} × ${insumo.presentacion}`;

function renderizarInventario() {
  const filtro = normalizar(id('buscar-insumo').value.trim());
  const soloBajos = id('filtrar-bajo').checked;
  const visibles = [...insumos.values()].filter(insumo => normalizar(insumo.nombre).includes(filtro) && (!soloBajos || stockBajo(insumo)));
  const bajos = [...insumos.values()].filter(stockBajo).length;
  id('stock-cuenta').textContent = `${plural(bajos, 'insumo con stock bajo', 'insumos con stock bajo')}`;
  const filas = visibles.map(insumo => {
    const fila = elemento('tr');
    const nombre = elemento('th', insumo.nombre);
    nombre.scope = 'row';
    const estado = elemento('td');
    const disponible = !stockBajo(insumo);
    estado.append(elemento('span', disponible ? 'En stock' : insumo.existencia ? 'Stock bajo' : 'Agotado', `pill ${disponible ? 'available' : 'low'}`));
    const accion = elemento('td', '', 'table-action');
    if (permisos.has('inventario.mover') || permisos.has('inventario.ajuste')) {
      const editar = boton('Ajustar stock', 'secondary', () => abrirInsumo(insumo));
      editar.setAttribute('aria-label', `Ajustar stock de ${insumo.nombre}`);
      accion.append(editar);
    }
    const existencia = elemento('td', medida(insumo.existencia, insumo.unidad));
    if (tienePresentacion(insumo)) existencia.append(elemento('small', ` ≈ ${enPresentaciones(insumo.existencia, insumo)}`, 'muted'));
    fila.append(nombre, existencia, elemento('td', medida(insumo.minimo, insumo.unidad)), estado, accion);
    return fila;
  });
  id('tabla-insumos').replaceChildren(...(filas.length ? filas : [filaMensaje(5, 'No hay insumos con esos filtros.')]));
}

let consultaInventario = 0;
async function cargarInventario() {
  const solicitud = ++consultaInventario;
  renderizarInventario();
  id('tabla-movimientos').replaceChildren(filaMensaje(5, 'Cargando movimientos…'));
  try {
    const datos = await solicitar(app.dataset.inventario);
    if (solicitud !== consultaInventario) return;
    sincronizarCatalogo([...productos.values()], datos.insumos);
    renderizarInventario();
    const filas = datos.movimientos.map(mov => {
      const fila = elemento('tr');
      const cantidad = `${mov.cantidad > 0 ? '+' : ''}${medida(mov.cantidad, mov.unidad)}`;
      fila.append(elemento('td', fechaCorta.format(new Date(mov.fecha))), elemento('td', mov.insumo),
        elemento('td', mov.venta ? `${mov.tipo} · #${mov.venta}` : mov.compra ? `${mov.tipo} · ${mov.compra}` : mov.tipo), elemento('td', cantidad),
        elemento('td', medida(mov.saldo, mov.unidad)));
      return fila;
    });
    id('tabla-movimientos').replaceChildren(...(filas.length ? filas : [filaMensaje(5, 'Aún no hay movimientos registrados.')]));
  } catch {
    if (solicitud !== consultaInventario) return;
    id('tabla-movimientos').replaceChildren(filaMensaje(5, 'No se pudo actualizar el inventario. Vuelve a abrir el módulo.'));
  }
}

const insumoModal = id('insumo-modal');
const insumoForm = id('insumo-form');
let insumoEditado;

function actualizarCamposStock() {
  const campos = insumoForm.elements;
  const operacion = campos.operacion.value;
  const usarCantidad = Boolean(insumoEditado) && operacion !== 'umbral';
  id('insumo-cantidad-label').hidden = !usarCantidad;
  campos.cantidad.disabled = !usarCantidad;
  campos.cantidad.required = usarCantidad;
  const enteros = insumoEditado?.unidad === 'u' && !campos.en_presentaciones.checked;
  campos.cantidad.min = operacion === 'ajuste' ? 0 : enteros ? 1 : 0.001;
  campos.cantidad.step = enteros ? 1 : 0.001;
  campos.minimo.step = (insumoEditado?.unidad ?? campos.unidad.value) === 'u' ? 1 : 0.001;
  campos.existencia.step = campos.unidad.value === 'u' ? 1 : 0.001;
  const conPresentacion = usarCantidad && tienePresentacion(insumoEditado);
  id('insumo-presentacion-campo').hidden = !conPresentacion;
  if (!conPresentacion) campos.en_presentaciones.checked = false;
  if (insumoEditado) {
    const etiqueta = { entrada: 'Cantidad a agregar', ajuste: 'Cantidad contada', merma: 'Cantidad a descontar' }[operacion] || '';
    const enPaquetes = campos.en_presentaciones.checked;
    id('insumo-cantidad-texto').textContent = `${etiqueta} (${enPaquetes ? insumoEditado.presentacion : insumoEditado.unidad})`;
    if (conPresentacion) {
      id('insumo-presentacion-texto').textContent = `Contar en ${insumoEditado.presentacion} (1 = ${medida(insumoEditado.contenido, insumoEditado.unidad)})`;
    }
    const cantidad = campos.cantidad.valueAsNumber;
    id('insumo-equivalencia').textContent = enPaquetes && cantidad > 0 ? `Equivale a ${medida(cantidad * insumoEditado.contenido, insumoEditado.unidad)}.` : '';
  }
}

function abrirInsumo(insumo) {
  insumoEditado = insumo;
  insumoForm.reset();
  const campos = insumoForm.elements;
  id('insumo-nuevo').hidden = Boolean(insumo);
  id('insumo-movimiento').hidden = !insumo;
  for (const nombre of ['nombre', 'unidad', 'existencia']) campos[nombre].disabled = Boolean(insumo);
  id('insumo-titulo').textContent = insumo ? `Ajustar ${insumo.nombre}` : 'Nuevo insumo';
  id('insumo-saldo').textContent = insumo ? `Existencia actual ${medida(insumo.existencia, insumo.unidad)}` : '';
  id('insumo-minimo-texto').textContent = insumo ? `Stock mínimo (${insumo.unidad})` : 'Stock mínimo';
  campos.minimo.value = insumo?.minimo ?? 0;
  actualizarCamposStock();
  aviso(id('insumo-estado'), '');
  insumoModal.showModal();
  (insumo ? campos.operacion : campos.nombre).focus();
}

id('nuevo-insumo').addEventListener('click', () => abrirInsumo(null));
id('buscar-insumo').addEventListener('input', renderizarInventario);
id('filtrar-bajo').addEventListener('change', renderizarInventario);
insumoForm.elements.operacion.addEventListener('change', actualizarCamposStock);
insumoForm.elements.en_presentaciones.addEventListener('change', actualizarCamposStock);
insumoForm.elements.unidad.addEventListener('change', actualizarCamposStock);
insumoForm.elements.cantidad.addEventListener('input', actualizarCamposStock);
for (const clave of ['cerrar-insumo', 'cancelar-insumo']) id(clave).addEventListener('click', () => insumoModal.close());
insumoForm.addEventListener('submit', async evento => {
  evento.preventDefault();
  const campos = insumoForm.elements;
  const guardar = insumoForm.querySelector('[type=submit]');
  const existente = insumoEditado;
  const minimo = campos.minimo.valueAsNumber;
  const datos = existente
    ? { operacion: campos.operacion.value, cantidad: campos.cantidad.disabled ? null : campos.cantidad.valueAsNumber, minimo,
        en_presentaciones: campos.en_presentaciones.checked }
    : { nombre: campos.nombre.value, unidad: campos.unidad.value, existencia: campos.existencia.valueAsNumber, minimo };
  guardar.disabled = true;
  try {
    const insumo = await solicitar(existente?.url || app.dataset.inventario, datos);
    insumos.set(insumo.id, insumo);
    sincronizarCatalogo([...productos.values()]);
    insumoModal.close();
    toast(existente ? 'Inventario actualizado.' : 'Insumo creado.');
    cargarInventario();
  } catch (fallo) {
    aviso(id('insumo-estado'), [400, 403].includes(fallo.status) ? fallo.message : 'No se pudo guardar el inventario. Intenta de nuevo.', 'error');
  } finally {
    guardar.disabled = false;
  }
});

const filtros = id('filtros');
let paginaActual = 1;
let consulta = 0;

async function cargarHistorial(pagina = 1) {
  const solicitud = ++consulta;
  const parametros = new URLSearchParams(new FormData(filtros));
  parametros.set('pagina', pagina);
  id('tabla-ventas').replaceChildren(filaMensaje(7, 'Cargando ventas…'));
  id('paginacion').textContent = '';
  id('anterior').disabled = true;
  id('siguiente').disabled = true;
  try {
    const resultado = await solicitar(`${app.dataset.ventas}?${parametros}`);
    if (solicitud !== consulta) return;
    id('ventas-hoy').textContent = resultado.hoy.ventas;
    id('total-hoy').textContent = usd(resultado.hoy.total);
    const filas = resultado.ventas.map(venta => {
      const fila = elemento('tr');
      const folio = elemento('th', `#${venta.folio}`);
      folio.scope = 'row';
      const enlace = elemento('a', venta.estado_sri ? 'Ver factura de prueba' : 'Ver comprobante', 'secondary');
      enlace.href = venta.ride;
      enlace.target = '_blank';
      enlace.rel = 'noopener';
      enlace.setAttribute('aria-label', `Ver comprobante ${venta.folio}`);
      const accion = elemento('td', '', 'table-action');
      accion.append(enlace);
      const estado = venta.estado_sri ? `${venta.estado} · SRI: ${venta.estado_sri}` : venta.estado;
      fila.append(folio, elemento('td', fechaCorta.format(new Date(venta.fecha))), elemento('td', venta.pago),
        elemento('td', venta.unidades), elemento('td', usd(venta.total)), elemento('td', estado), accion);
      return fila;
    });
    id('tabla-ventas').replaceChildren(...(filas.length ? filas : [filaMensaje(7, 'No hay ventas con los filtros seleccionados.')]));
    paginaActual = resultado.pagina;
    id('paginacion').textContent = `${plural(resultado.registros, 'venta', 'ventas')} · Página ${paginaActual} de ${resultado.paginas}`;
    id('anterior').disabled = paginaActual <= 1;
    id('siguiente').disabled = paginaActual >= resultado.paginas;
  } catch (fallo) {
    if (solicitud !== consulta) return;
    id('tabla-ventas').replaceChildren(filaMensaje(7, [400, 403].includes(fallo.status) ? fallo.message : 'No se pudo cargar el historial. Vuelve a filtrar.'));
  }
}

filtros.addEventListener('submit', evento => { evento.preventDefault(); cargarHistorial(); });
let esperaHistorial = 0;
filtros.addEventListener('input', () => {
  clearTimeout(esperaHistorial);
  esperaHistorial = setTimeout(() => cargarHistorial(), 300);
});
filtros.addEventListener('reset', () => setTimeout(cargarHistorial, 0));
id('anterior').addEventListener('click', () => cargarHistorial(paginaActual - 1));
id('siguiente').addEventListener('click', () => cargarHistorial(paginaActual + 1));

const formularioAjustes = id('ajustes');
formularioAjustes.addEventListener('submit', async evento => {
  evento.preventDefault();
  const guardar = formularioAjustes.querySelector('[type=submit]');
  const campos = formularioAjustes.elements;
  guardar.disabled = true;
  try {
    Object.assign(config, await solicitar(app.dataset.ajustes, {
      negocio: campos.negocio.value, terminal: campos.terminal.value, pago_predeterminado: campos.pago_predeterminado.value,
      descuento_maximo: campos.descuento_maximo.valueAsNumber, exigir_receta: campos.exigir_receta.checked,
      aviso_privacidad: campos.aviso_privacidad.value,
    }));
    campos.negocio.value = config.negocio;
    campos.terminal.value = config.terminal;
    app.dataset.negocio = config.negocio;
    id('marca').textContent = config.negocio;
    id('terminal').textContent = config.terminal;
    document.title = `${config.negocio} | Punto de venta`;
    if (!pedido.size && !intento) limpiarPedido();
    guardarPedido();
    renderizarPago();
    refrescarCatalogo().catch(() => {});
    aviso(id('ajustes-estado'), 'Ajustes guardados.');
    mostrarPendientes(config.pendientes);
    delete config.pendientes;
  } catch (fallo) {
    aviso(id('ajustes-estado'), [400, 403].includes(fallo.status) ? fallo.message : 'No se pudieron guardar los ajustes. Intenta de nuevo.', 'error');
  } finally {
    guardar.disabled = false;
  }
});

// Al activar el control de inventario se listan los productos que quedarían sin poder venderse.
function mostrarPendientes(pendientes) {
  const nota = id('pendientes-control');
  const partes = [];
  const lista = nombres => nombres.slice(0, 8).join(', ') + (nombres.length > 8 ? ` y ${nombres.length - 8} más` : '');
  if (pendientes?.sin_receta.length) partes.push(`Sin receta (no se podrán vender): ${lista(pendientes.sin_receta)}.`);
  if (pendientes?.sin_stock.length) partes.push(`Insumos sin stock (bloquean las ventas que los usan): ${lista(pendientes.sin_stock)}.`);
  aviso(nota, partes.join(' '), 'error');
}

const titulos = { venta: 'Punto de venta', productos: 'Productos', inventario: 'Inventario', historial: 'Historial', ajustes: 'Ajustes' };
// Solo se puede abrir un módulo si el menú lo muestra, y el menú se arma según los permisos del rol.
const modulosPermitidos = [...document.querySelectorAll('[data-module]')].map(enlace => enlace.dataset.module);
function navegar() {
  const hash = location.hash.slice(1);
  const modulo = modulosPermitidos.includes(hash) ? hash : modulosPermitidos[0];
  if (modulo !== 'venta' && panelOrden.open) panelOrden.close();
  for (const enlace of document.querySelectorAll('[data-module]')) {
    if (enlace.dataset.module === modulo) enlace.setAttribute('aria-current', 'page');
    else enlace.removeAttribute('aria-current');
  }
  for (const nombre of Object.keys(titulos)) id(`module-${nombre}`).hidden = nombre !== modulo;
  id('titulo-modulo').textContent = titulos[modulo] || 'Sin módulos disponibles';
  if (modulo === 'historial') cargarHistorial();
  if (modulo === 'inventario') cargarInventario();
}

window.addEventListener('hashchange', () => {
  if (location.hash === '#contenido') return;
  navegar();
  id('contenido').focus();
  window.scrollTo(0, 0);
});
id('fecha-actual').textContent = new Intl.DateTimeFormat('es-EC', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'America/Guayaquil' }).format(new Date());
restaurarPedido();
if (intento) aviso(id('estado'), 'Hay un cobro pendiente de confirmar. Reintenta el mismo cobro.', 'error');
renderizarCategorias();
renderizarCatalogo();
renderizarPedido();
renderizarAdmin();
navegar();
