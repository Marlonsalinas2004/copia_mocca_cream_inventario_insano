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
