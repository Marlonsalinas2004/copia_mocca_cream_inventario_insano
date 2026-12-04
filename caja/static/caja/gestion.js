'use strict';

const agregar = document.getElementById('compra-agregar');
if (agregar) {
  const lista = document.getElementById('compra-lineas');
  const total = document.getElementById('id_form-TOTAL_FORMS');
  const maximo = Number(document.getElementById('id_form-MAX_NUM_FORMS').value);
  const plantilla = document.getElementById('compra-linea-template');
  agregar.disabled = Number(total.value) >= maximo;
  agregar.addEventListener('click', () => {
    const indice = Number(total.value);
    if (indice >= maximo) return;
    const fila = plantilla.content.cloneNode(true);
    for (const nodo of fila.querySelectorAll('[name], [id], [for]')) {
      for (const atributo of ['name', 'id', 'for', 'aria-describedby']) {
        const valor = nodo.getAttribute(atributo);
        if (valor) nodo.setAttribute(atributo, valor.replaceAll('__prefix__', indice));
      }
    }
    lista.append(fila);
    total.value = indice + 1;
    agregar.disabled = indice + 1 >= maximo;
    lista.lastElementChild.querySelector('select').focus();
  });
}

// Los insumos medidos en unidades «(u)» solo admiten cantidades enteras: el campo avanza de 1 en 1.
function ajustarCantidad(selector) {
  const fila = selector.closest('tr, .compra-linea');
  const entrada = fila?.querySelector('input[type=number]');
  if (!entrada) return;
  const enUnidades = /\(u\)$/.test(selector.selectedOptions[0]?.textContent.trim() || '');
  entrada.step = enUnidades ? '1' : '0.001';
  if (enUnidades && entrada.min && Number(entrada.min) > 0) entrada.min = '1';
  else if (!enUnidades && entrada.min === '1') entrada.min = '0.001';
}

const selectoresInsumo = 'select[name$="-insumo"]';
for (const selector of document.querySelectorAll(selectoresInsumo)) ajustarCantidad(selector);
document.addEventListener('change', evento => {
  if (evento.target.matches?.(selectoresInsumo)) ajustarCantidad(evento.target);
});

// Filtro en la misma página (Conteo de inventario): oculta filas sin perder las cantidades ya escritas.
const sinTildes = texto => texto.toLocaleLowerCase('es').normalize('NFD').replace(/\p{Diacritic}/gu, '');
for (const entrada of document.querySelectorAll('[data-filtrar-filas]')) {
  const cuerpo = document.getElementById(entrada.dataset.filtrarFilas);
  const cuenta = document.querySelector(`[data-filtro-cuenta="${entrada.dataset.filtrarFilas}"]`);
  entrada.addEventListener('input', () => {
    const terminos = sinTildes(entrada.value).split(/\s+/).filter(Boolean);
    let visibles = 0;
    for (const fila of cuerpo.rows) {
      const encabezado = fila.querySelector('th');
      const coincide = !encabezado || terminos.every(termino => sinTildes(encabezado.textContent).includes(termino));
      fila.hidden = !coincide;
      if (coincide) visibles++;
    }
    if (cuenta) cuenta.textContent = terminos.length ? `${visibles} insumo${visibles === 1 ? '' : 's'}` : '';
  });
}

// Búsqueda en tiempo real: al escribir o cambiar un filtro se piden los resultados al servidor y se reemplaza
// solo la lista, sin recargar la página ni perder el foco del buscador.
for (const formulario of document.querySelectorAll('form[data-en-vivo]')) {
  const seccion = formulario.closest('section') || document;
  let espera = 0;
  let controlador = null;

  const actualizar = async () => {
    const url = new URL(formulario.getAttribute('action') || location.pathname, location.href);
    url.search = new URLSearchParams(new FormData(formulario)).toString();
    controlador?.abort();
    controlador = new AbortController();
    seccion.querySelector('[data-resultados]')?.setAttribute('aria-busy', 'true');
    try {
      const respuesta = await fetch(url, { signal: controlador.signal, headers: { Accept: 'text/html' } });
      if (respuesta.redirected || !respuesta.ok) {
        location.assign(respuesta.redirected ? respuesta.url : url);
        return;
      }
      const pagina = new DOMParser().parseFromString(await respuesta.text(), 'text/html');
      for (const selector of ['[data-resultados]', '[data-busqueda-estado]']) {
        const actual = seccion.querySelector(selector);
        const nuevo = pagina.querySelector(selector);
        if (actual && nuevo) actual.replaceWith(document.importNode(nuevo, true));
      }
      history.replaceState(null, '', url);
    } catch (fallo) {
      if (fallo.name !== 'AbortError') location.assign(url);
    } finally {
      seccion.querySelector('[data-resultados]')?.removeAttribute('aria-busy');
    }
  };

  formulario.classList.add('en-vivo');
  formulario.addEventListener('input', () => {
    clearTimeout(espera);
    espera = setTimeout(actualizar, 250);
  });
  formulario.addEventListener('submit', evento => {
    evento.preventDefault();
    clearTimeout(espera);
    actualizar();
  });
}
