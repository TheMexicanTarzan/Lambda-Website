/* Copiar el correo. Sin este script o sin portapapeles, el botón no aparece. */
(() => {
  'use strict';

  const button = document.querySelector('[data-copy]');
  if (!button || !navigator.clipboard) return;

  const label = button.querySelector('[data-copy-label]');
  const use = button.querySelector('use');
  const status = document.querySelector('[data-copy-status]');
  const idle = { text: label.textContent, icon: use.getAttribute('href') };
  let timer;

  const show = (text, icon, message) => {
    label.textContent = text;
    use.setAttribute('href', icon);
    status.textContent = message;
    button.classList.toggle('is-copied', message !== '');
  };

  button.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(button.dataset.copy);
    } catch {
      // Permiso denegado: se deja el correo seleccionado para copiarlo a mano.
      getSelection().selectAllChildren(document.querySelector('.contact-address'));
      return;
    }
    clearTimeout(timer);
    show('Copiado', idle.icon.replace('i-copy', 'i-check'), 'Copiado');
    timer = setTimeout(() => show(idle.text, idle.icon, ''), 2000);
  });

  button.closest('[data-copy-item]').hidden = false;
})();
