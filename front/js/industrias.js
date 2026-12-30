// Industrias: convierte las 9 fichas en pestañas. Sin este script se leen una tras otra.
(() => {
    const explorer = document.querySelector('.industry-explorer');
    if (!explorer) return;

    const list = explorer.querySelector('.industry-tabs');
    const tabs = [...list.querySelectorAll('a')];
    const articles = tabs.map(tab => document.getElementById(tab.hash.slice(1)));
    const panels = articles.map(article => article.parentElement);
    const vertical = matchMedia('(min-width: 900px)'); // el mismo corte que industrias.css
    let selected = 0;

    // En la fila horizontal, deja a la vista la pestaña elegida sin mover la página.
    function reveal() {
        if (vertical.matches) return;
        const box = tabs[selected].getBoundingClientRect();
        const view = list.getBoundingClientRect();
        if (box.left < view.left || box.right > view.right) {
            list.scrollLeft += box.left - view.left - (view.width - box.width) / 2;
        }
    }

    // Lleva la marca a la pestaña elegida; industrias.css la dibuja y la desliza.
    function mark() {
        const tab = tabs[selected];
        // En fila, la línea va bajo el tramo recto de la píldora.
        const inset = vertical.matches ? 0 : tab.offsetHeight / 2;
        const length = vertical.matches ? tab.offsetHeight : tab.offsetWidth - 2 * inset;
        const top = vertical.matches ? tab.offsetTop : tab.offsetTop + tab.offsetHeight + 2;
        list.style.setProperty('--tab-x', `${tab.offsetLeft + inset}px`);
        list.style.setProperty('--tab-y', `${top}px`);
        list.style.setProperty('--tab-scale', length / 100);
    }

    function select(index) {
        selected = index;
        tabs.forEach((tab, i) => {
            tab.setAttribute('aria-selected', i === index);
            tab.tabIndex = i === index ? 0 : -1;
            panels[i].hidden = i !== index;
        });
        mark();
        reveal();
    }

    // Elegida por la persona: la dirección la acompaña, sin saltos ni entradas en el historial.
    function choose(index) {
        list.classList.add('is-sliding'); // al cargar aparece en su sitio, sin recorrido
        select(index);
        history.replaceState(history.state, '', tabs[index].hash);
    }

    const fromHash = () => articles.findIndex(article => '#' + article.id === location.hash);

    function openFromHash() {
        const index = fromHash();
        if (index < 0) return;
        select(index);
        // El mismo destino que usa el navegador; el margen de arriba lo pone el CSS.
        articles[index].scrollIntoView();
    }

    function orient() {
        list.setAttribute('aria-orientation', vertical.matches ? 'vertical' : 'horizontal');
        reveal();
    }

    explorer.classList.add('is-tabbed');
    list.setAttribute('role', 'tablist');
    list.setAttribute('aria-labelledby', 'industrias-titulo');
    tabs.forEach((tab, i) => {
        tab.id = 'tab-' + articles[i].id;
        panels[i].id = 'panel-' + articles[i].id;
        tab.setAttribute('role', 'tab');
        tab.setAttribute('aria-controls', panels[i].id);
        panels[i].setAttribute('role', 'tabpanel');
        panels[i].setAttribute('aria-labelledby', tab.id);
        panels[i].tabIndex = 0; // no tiene nada enfocable dentro
    });

    list.addEventListener('click', event => {
        const index = tabs.indexOf(event.target.closest('a'));
        if (index < 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        choose(index);
    });

    list.addEventListener('keydown', event => {
        const index = tabs.indexOf(event.target);
        if (index < 0 || event.ctrlKey || event.metaKey || event.altKey) return;
        const [back, forward] = vertical.matches ? ['ArrowUp', 'ArrowDown'] : ['ArrowLeft', 'ArrowRight'];
        const next = {
            [back]: (index + tabs.length - 1) % tabs.length,
            [forward]: (index + 1) % tabs.length,
            Home: 0,
            End: tabs.length - 1,
            ' ': index, // un enlace no se activa solo con la barra
        }[event.key];
        if (next === undefined) return;
        event.preventDefault();
        choose(next);
        tabs[next].focus();
    });

    vertical.addEventListener('change', orient);
    addEventListener('resize', reveal);
    addEventListener('hashchange', openFromHash);
    // El navegador puede reposicionar la página al terminar de cargar.
    addEventListener('load', openFromHash);

    // Las medidas cambian al llegar la fuente y al pasar de fila a columna.
    const resized = new ResizeObserver(mark);
    [list, ...tabs].forEach(element => resized.observe(element));

    orient();
    select(Math.max(fromHash(), 0));
    openFromHash();
})();
