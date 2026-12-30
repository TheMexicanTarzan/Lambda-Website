/* Simulador de filas M/M/c para [data-queue-sim]. Sin dependencias. */
(() => {
  'use strict';

  const MU = 20; // cobros por hora y caja: uno cada 3 minutos
  const MAX_BOXES = 8;
  const MAX_DOTS = 40;
  const FULL = 'La fila crece sin parar: llegan más clientes de los que estas cajas pueden cobrar.';

  // Evita mostrar "0.0 min" cuando sí hay un poco de espera.
  const minutes = m => `${m < 0.05 ? '<\u00a00.1' : m.toFixed(1)} min`;

  // lambda y mu en clientes por hora; c es el número de cajas.
  function mmc(lambda, mu, c) {
    if (lambda >= c * mu) return { stable: false, pWait: 1, wqMin: Infinity, lq: Infinity };
    const a = lambda / mu;
    let b = 1; // Erlang B, por recurrencia
    for (let n = 1; n <= c; n++) b = a * b / (n + a * b);
    const pWait = c * b / (c - a * (1 - b)); // Erlang C
    const wq = pWait / (c * mu - lambda); // horas
    return { stable: true, pWait, wqMin: wq * 60, lq: lambda * wq };
  }

  const api = window.LambdaQueue = { mmc };

  const control = (id, label, min, max, step, value, extra = '') => `
    <div class="queue-sim__control">
      <label for="${id}">${label}</label>
      <span class="queue-sim__value" aria-hidden="true"></span>
      <input id="${id}" type="range" min="${min}" max="${max}" step="${step}" value="${value}" autocomplete="off"${extra}>
    </div>`;

  function init(root, index) {
    const id = `queue-sim-${index}`;
    const fallback = root.querySelector('.queue-sim__fallback');
    if (fallback) fallback.hidden = true;

    root.insertAdjacentHTML('beforeend', `
      <figcaption class="queue-sim__title">¿Cuántas cajas conviene abrir?</figcaption>
      ${control(`${id}-l`, 'Clientes por hora (λ)', 10, 140, 5, 90, ` aria-describedby="${id}-n"`)}
      <p class="queue-sim__note" id="${id}-n">En teoría de colas, λ es el ritmo al que llegan los clientes.</p>
      ${control(`${id}-c`, 'Cajas abiertas', 1, MAX_BOXES, 1, 5)}
      <p class="queue-sim__note">Cada cobro toma 3 minutos en promedio. Modelo de colas M/M/c.</p>
      <div class="queue-sim__scene" aria-hidden="true">
        <div class="queue-sim__boxes">${'<i></i>'.repeat(MAX_BOXES)}</div>
        <div class="queue-sim__queue">
          <div class="queue-sim__dots">${'<i></i>'.repeat(MAX_DOTS)}</div>
          <span class="queue-sim__extra"></span>
        </div>
      </div>
      <div class="queue-sim__result">
        <div class="queue-sim__stable">
          <p>Espera media en la fila: <strong class="queue-sim__wait"></strong></p>
          <p class="queue-sim__share"></p>
        </div>
        <p class="queue-sim__full">${FULL}</p>
      </div>
      <p class="queue-sim__more"></p>
      <a class="queue-sim__link" href="proyectos.html#filas">Cómo estudiamos un caso así</a>
      <p class="queue-sim__sr" aria-live="polite" aria-atomic="true"></p>`);

    const $ = selector => root.querySelector(selector);
    const [lambdaInput, boxesInput] = root.querySelectorAll('input');
    const values = root.querySelectorAll('.queue-sim__value');
    const boxes = root.querySelectorAll('.queue-sim__boxes i');
    const dots = root.querySelectorAll('.queue-sim__dots i');
    const wait = $('.queue-sim__wait');
    const share = $('.queue-sim__share');
    const more = $('.queue-sim__more');
    const extra = $('.queue-sim__extra');
    const live = $('.queue-sim__sr');
    let summary = '';
    dots.forEach((dot, i) => dot.style.setProperty('--i', i)); // turno de entrada

    function render() {
      const lambda = Number(lambdaInput.value);
      const c = Number(boxesInput.value);
      const now = api.mmc(lambda, MU, c);
      const next = c < MAX_BOXES ? api.mmc(lambda, MU, c + 1) : null;
      const waiting = now.stable ? Math.round(now.lq) : Infinity;

      values[0].textContent = lambda;
      values[1].textContent = c;
      boxes.forEach((box, i) => box.classList.toggle('is-on', i < c));
      dots.forEach((dot, i) => dot.classList.toggle('is-on', i < waiting));
      extra.textContent = waiting <= MAX_DOTS ? '' : now.stable ? `+${waiting - MAX_DOTS}` : '+∞';

      root.classList.toggle('is-full', !now.stable);
      wait.textContent = now.stable ? minutes(now.wqMin) : '';
      share.textContent = now.stable ? `${Math.round(now.pWait * 100)} de cada 100 clientes hacen fila` : '';
      // Se omite con 8 cajas y cuando una caja más tampoco alcanza.
      more.textContent = next && next.stable ? `Con una caja más: ${minutes(next.wqMin)}` : '';

      const lead = now.stable ? `Espera media en la fila: ${wait.textContent}. ${share.textContent}.` : FULL;
      summary = more.textContent ? `${lead} ${more.textContent}.` : lead;
    }

    root.addEventListener('input', render); // mientras se arrastra
    root.addEventListener('change', () => { // al soltar
      render();
      live.textContent = summary;
    });
    render();
    root.classList.add('is-ready');
  }

  const start = () => document.querySelectorAll('[data-queue-sim]:not(.is-ready)').forEach(init);
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
