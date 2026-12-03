'use strict';

// Cierra la sesión del operador tras un tiempo sin actividad y mantiene viva la sesión mientras se trabaja.
(() => {
  const script = document.currentScript;
  const formulario = document.getElementById('sesion-inactividad');
  if (!script || !formulario) return;
  const limite = (Number(script.dataset.minutos) || 15) * 60_000;
  const pulso = script.dataset.pulso;
  let temporizador = 0;
  let ultimoPulso = Date.now();

  const avisarServidor = async () => {
    ultimoPulso = Date.now();
    try {
      const respuesta = await fetch(pulso, { headers: { Accept: 'application/json' }, cache: 'no-store' });
      if (respuesta.status === 401) location.assign(`${script.dataset.ingreso}?motivo=inactividad`);
    } catch { /* Sin conexión: el servidor volverá a validar en la próxima operación. */ }
  };

  const actividad = () => {
    clearTimeout(temporizador);
    temporizador = setTimeout(() => formulario.submit(), limite);
    if (Date.now() - ultimoPulso > 60_000) avisarServidor();
  };

  for (const evento of ['pointerdown', 'keydown', 'wheel', 'touchstart']) {
    addEventListener(evento, actividad, { passive: true });
  }
  actividad();
})();
