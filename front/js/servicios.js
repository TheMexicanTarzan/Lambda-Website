// Servicios: abre el desplegable del hash y marca en el índice la sección visible.
(() => {
    const list = document.querySelector('.services-list');
    const nav = document.querySelector('.services-nav');
    if (!list || !nav) return;

    const links = [...nav.querySelectorAll('a')];
    let current = null;

    const targetOf = hash => document.getElementById(hash.slice(1));

    // Alto que tapa la fila fija del índice en móvil (0 en escritorio).
    const covered = () => parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop) || 0;

    function openFromHash() {
        const target = location.hash && targetOf(location.hash);
        if (!target || !target.matches('details.service')) return;
        list.classList.add('is-jumping');
        target.open = true;
        target.scrollIntoView();
        requestAnimationFrame(() => requestAnimationFrame(() => list.classList.remove('is-jumping')));
    }

    // En la fila horizontal, deja un enlace completo a la vista sin mover la página.
    function reveal(link) {
        const row = link.closest('ul');
        const box = link.getBoundingClientRect();
        const view = row.getBoundingClientRect();
        if (box.left < view.left || box.right > view.right) {
            row.scrollLeft += box.left - view.left - (view.width - box.width) / 2;
        }
    }

    // Con el teclado, el navegador deja cortado el enlace que solo se ve a medias.
    nav.addEventListener('focusin', event => reveal(event.target));

    function mark() {
        // La sección actual es la última que ya pasó por la parte alta de la ventana.
        let next = links[0];
        for (const link of links) {
            const target = targetOf(link.hash);
            if (target && target.getBoundingClientRect().top <= covered() + 80) next = link;
        }
        if (next === current) return;
        if (current) current.removeAttribute('aria-current');
        next.setAttribute('aria-current', 'location');
        current = next;
        reveal(next);
    }

    let queued = false;
    function schedule() {
        if (queued) return;
        queued = true;
        requestAnimationFrame(() => {
            queued = false;
            mark();
        });
    }

    // Al cerrarse el panel de arriba, el título tocado puede quedar fuera de la vista.
    list.addEventListener('click', event => {
        const summary = event.target.closest('summary');
        if (!summary) return;
        setTimeout(() => {
            if (summary.parentElement.open && summary.getBoundingClientRect().top < covered()) {
                summary.parentElement.scrollIntoView();
            }
        }, 300); // más que --dur
    });

    // Un enlace al hash que ya está en la barra no dispara hashchange.
    document.addEventListener('click', event => {
        const link = event.target.closest('a[href]');
        if (link && link.hash && link.hash === location.hash && link.pathname === location.pathname) {
            event.preventDefault();
            openFromHash();
        }
    });

    addEventListener('hashchange', openFromHash);
    addEventListener('scroll', schedule, { passive: true });
    addEventListener('resize', schedule);
    list.addEventListener('toggle', schedule, true);
    addEventListener('load', () => {
        openFromHash();
        schedule();
    });

    openFromHash();
    mark();
})();
