'use strict';

const viewport = window.visualViewport;
if (viewport) {
  let actualizacion = 0;
  const ajustar = () => {
    actualizacion = 0;
    const raiz = document.documentElement;
    const normal = Math.abs(viewport.scale - 1) < 0.01;
    const arriba = normal ? Math.round(viewport.offsetTop) : 0;
    const alto = normal ? Math.round(viewport.height) : raiz.clientHeight;
    const teclado = Math.max(0, raiz.clientHeight - alto - arriba);
    raiz.style.setProperty('--alto-visible', `${alto}px`);
    raiz.style.setProperty('--arriba-visible', `${arriba}px`);
    raiz.style.setProperty('--espacio-teclado', `${teclado}px`);
  };
  const programar = () => {
    if (!actualizacion) actualizacion = requestAnimationFrame(ajustar);
  };
  viewport.addEventListener('resize', programar);
  viewport.addEventListener('scroll', programar);
  ajustar();
}

for (const zona of document.querySelectorAll('.table-wrap')) {
  const tabla = zona.querySelector('table');
  if (!tabla) continue;
  const titulo = zona.parentElement.querySelector('h2, h3, summary') || zona.closest('section')?.querySelector('h2');
  const aviso = document.createElement('p');
  aviso.className = 'table-scroll-hint';
  aviso.textContent = 'Desliza la tabla para ver todas las columnas.';
  aviso.hidden = true;
  zona.after(aviso);

  const medir = () => {
    const desborda = zona.clientWidth > 0 && zona.scrollWidth > zona.clientWidth + 2;
    aviso.hidden = !desborda;
    if (desborda) {
      zona.tabIndex = 0;
      zona.setAttribute('role', 'region');
      zona.setAttribute('aria-label', titulo?.textContent.trim() || 'Tabla con desplazamiento horizontal');
    } else {
      zona.removeAttribute('tabindex');
      zona.removeAttribute('role');
      zona.removeAttribute('aria-label');
    }
  };
  const observador = new ResizeObserver(medir);
  observador.observe(zona);
  observador.observe(tabla);
  medir();
}
