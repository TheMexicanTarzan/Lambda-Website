#!/usr/bin/env python3
"""Comprobaciones en navegador (R1 a R5) y capturas de front/.

  R1 sin errores de consola ni 404        R4 sin violaciones serias de axe-core
  R2 sin scroll horizontal                R5 CLS < 0.05 y LCP < 2.5 s en local
  R3 sin texto recortado al abrir cada desplegable

Uso (con las dependencias de tools/requirements-dev.txt y Edge instalado):
  python tools/render_check.py               comprobaciones y capturas en .qa/current/
  python tools/render_check.py --baseline    guarda las capturas de referencia
  python tools/render_check.py --compare     compara contra la referencia
  python tools/render_check.py --only R3 --widths 390 servicios.html

Sale con 0 si todo pasa, 1 si algo falla (o una captura cambia más que el
umbral) y 2 si no se puede ejecutar.
"""
import argparse
import contextlib
import functools
import hashlib
import http.server
import shutil
import sys
import threading
import urllib.request
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parent
QA = REPO / ".qa"

AXE_VERSION = "4.10.3"
AXE_URL = f"https://cdn.jsdelivr.net/npm/axe-core@{AXE_VERSION}/axe.min.js"
AXE_SHA256 = "880970c081707360e64f34cea25ff91892f5bc95675b0776925b9709dd8a68bb"
AXE_PATH = TOOLS / "vendor" / "axe.min.js"

WIDTHS = {390: 844, 820: 1180, 1440: 900}  # ancho: alto de la ventana
# Para que dos capturas de la misma página salgan iguales.
BROWSER_ARGS = ["--disable-gpu", "--disable-partial-raster",
                "--disable-skia-runtime-opts", "--force-color-profile=srgb"]
# Diferencia por canal (de 255) que se toma como ruido: Edge a veces redondea
# los degradados un nivel distinto entre dos corridas.
NOISE_LEVELS = 2
CHECKS = {
    "R1": "sin errores de consola ni 404",
    "R2": "sin scroll horizontal",
    "R3": "sin texto recortado al abrir los desplegables",
    "R4": "sin violaciones serious o critical de axe-core",
    "R5": "CLS menor a 0.05 y LCP menor a 2.5 s",
}
MAX_CLS = 0.05
MAX_LCP_MS = 2500
DISCLOSURES = ".toggle-details, details > summary"

# Se inyecta antes de cargar la página para medir LCP y CLS (ventanas de sesión).
VITALS_JS = """
(() => {
  window.__vitals = { lcp: null, cls: 0 };
  let session = 0, first = 0, last = 0;
  new PerformanceObserver(list => {
    for (const e of list.getEntries()) window.__vitals.lcp = e.startTime;
  }).observe({ type: 'largest-contentful-paint', buffered: true });
  new PerformanceObserver(list => {
    for (const e of list.getEntries()) {
      if (e.hadRecentInput) continue;
      if (session && e.startTime - last < 1000 && e.startTime - first < 5000) session += e.value;
      else { session = e.value; first = e.startTime; }
      last = e.startTime;
      window.__vitals.cls = Math.max(window.__vitals.cls, session);
    }
  }).observe({ type: 'layout-shift', buffered: true });
})();
"""

SETTLE_JS = """
async () => {
  const limit = ms => new Promise(r => setTimeout(r, ms));
  await document.fonts.ready;
  await Promise.race([Promise.all([...document.images].map(i => i.decode().catch(() => {}))), limit(5000)]);
  const finite = document.getAnimations().filter(a =>
    a.timeline === document.timeline && a.playState === 'running' &&
    a.effect && a.effect.getComputedTiming().endTime !== Infinity);
  await Promise.race([Promise.all(finite.map(a => a.finished.catch(() => {}))), limit(5000)]);
}
"""

# Recorre la página para que carguen las imágenes diferidas y los observadores.
SCROLL_JS = """
async () => {
  const wait = ms => new Promise(r => setTimeout(r, ms));
  const root = document.documentElement;
  const previous = root.style.scrollBehavior;
  root.style.scrollBehavior = 'auto';
  for (let y = 0; y < root.scrollHeight; y += Math.round(innerHeight / 2)) {
    scrollTo(0, y);
    await wait(40);
  }
  scrollTo(0, root.scrollHeight);
  await wait(80);
  scrollTo(0, 0);
  await wait(80);
  root.style.scrollBehavior = previous;
}
"""

OPEN_PANEL_JS = """
trigger => {
  const details = trigger.tagName === 'SUMMARY' ? trigger.parentElement : null;
  const panel = details || document.getElementById(trigger.getAttribute('aria-controls')) ||
    trigger.closest('.service-item')?.querySelector('.service-details');
  if (!panel) return null;
  const name = (details || panel.closest('[id]') || panel).id ||
    trigger.closest('[id]')?.id || trigger.textContent.trim().slice(0, 40);
  if (!(details && details.open) && trigger.getAttribute('aria-expanded') !== 'true') trigger.click();
  panel.setAttribute('data-qa-panel', '');
  return name;
}
"""

# Texto recortado: cajas del panel cuyo contenido no cabe, y líneas de texto
# que se salen de un contenedor con overflow hidden o clip.
CLIPPED_JS = """
() => {
  const panel = document.querySelector('[data-qa-panel]');
  const cut = v => v === 'hidden' || v === 'clip';
  const problems = [];
  const box = panel.getBoundingClientRect();
  if (box.height < 1 || getComputedStyle(panel).visibility === 'hidden') return ['el panel no se abrió'];
  const label = el => el.tagName.toLowerCase() + (el.classList.length ? '.' + [...el.classList].join('.') : '');
  for (const el of [panel, ...panel.querySelectorAll('*')]) {
    if (el.clientWidth <= 1 || el.clientHeight <= 1) continue;
    const s = getComputedStyle(el);
    const dy = cut(s.overflowY) ? el.scrollHeight - el.clientHeight : 0;
    const dx = cut(s.overflowX) && s.textOverflow !== 'ellipsis' ? el.scrollWidth - el.clientWidth : 0;
    if (dy > 1) problems.push(`${label(el)}: sobran ${dy} px de alto`);
    if (dx > 1) problems.push(`${label(el)}: sobran ${dx} px de ancho`);
  }
  if (problems.length) return problems;
  const walker = document.createTreeWalker(panel, NodeFilter.SHOW_TEXT);
  const range = document.createRange();
  for (let node; (node = walker.nextNode());) {
    if (!node.textContent.trim() || node.parentElement.closest('svg')) continue;
    if (node.parentElement.clientWidth === 1) continue;  // solo para lector de pantalla
    range.selectNodeContents(node);
    for (const r of range.getClientRects()) {
      for (let a = node.parentElement; a && a !== document.documentElement; a = a.parentElement) {
        const s = getComputedStyle(a), b = a.getBoundingClientRect();
        const dy = cut(s.overflowY) ? Math.max(r.bottom - b.bottom, b.top - r.top) : 0;
        const dx = cut(s.overflowX) ? Math.max(r.right - b.right, b.left - r.left) : 0;
        if (Math.max(dx, dy) > 1) {
          return [`"${node.textContent.trim().slice(0, 40)}" se sale ${Math.round(Math.max(dx, dy))} px de ${label(a)}`];
        }
      }
    }
  }
  return [];
}
"""

AXE_JS = """
async () => {
  const result = await axe.run(document, { resultTypes: ['violations', 'incomplete'] });
  const contrast = result.incomplete.find(v => v.id === 'color-contrast');
  return {
    // Con fondos degradados o translúcidos axe no decide el contraste.
    undecided: contrast ? contrast.nodes.length : 0,
    violations: result.violations
      .filter(v => v.impact === 'serious' || v.impact === 'critical')
      .map(v => ({ id: v.id, impact: v.impact, help: v.help, count: v.nodes.length,
                   targets: v.nodes.slice(0, 3).map(n => n.target.join(' ')) })),
  };
}
"""


class Handler(http.server.SimpleHTTPRequestHandler):
    # El registro de Windows a veces da tipos equivocados a .js y .svg.
    extensions_map = {
        **http.server.SimpleHTTPRequestHandler.extensions_map,
        ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml",
        ".woff2": "font/woff2", ".png": "image/png",
    }

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *args):
        pass


class Server(http.server.ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass  # conexiones que el navegador corta al recargar


@contextlib.contextmanager
def serve(root):
    server = Server(("127.0.0.1", 0), functools.partial(Handler, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/"
    finally:
        server.shutdown()
        server.server_close()


def ensure_axe():
    if AXE_PATH.is_file():
        data = AXE_PATH.read_bytes()
    else:
        print(f"Descargando axe-core {AXE_VERSION} a {AXE_PATH.relative_to(REPO)}...")
        request = urllib.request.Request(AXE_URL, headers={"User-Agent": "render-check"})
        with urllib.request.urlopen(request, timeout=60) as response:
            data = response.read()
    if hashlib.sha256(data).hexdigest() != AXE_SHA256:
        raise RuntimeError(f"{AXE_PATH} no coincide con axe-core {AXE_VERSION}; bórralo y reintenta")
    if not AXE_PATH.is_file():
        AXE_PATH.parent.mkdir(parents=True, exist_ok=True)
        AXE_PATH.write_bytes(data)


class Run:
    def __init__(self, browser, base, wanted):
        self.browser, self.base, self.wanted = browser, base, wanted
        self.found = {name: [] for name in wanted}
        self.undecided = 0  # textos cuyo contraste axe no pudo calcular

    def fail(self, check, where, message):
        if check in self.found and (where, message) not in self.found[check]:
            self.found[check].append((where, message))

    def open(self, width, where, **options):
        """Contexto nuevo (sin caché) con los errores conectados a R1."""
        context = self.browser.new_context(
            viewport={"width": width, "height": WIDTHS.get(width, 900)},
            device_scale_factor=1, locale="es-MX", **options)
        page = context.new_page()
        local = lambda url: url.replace(self.base, "")

        def console(message):
            if message.type == "error":
                url = message.location.get("url", "")
                suffix = f" ({local(url)})" if url else ""
                self.fail("R1", where, f"consola: {message.text}{suffix}")

        def failed(request):
            if request.failure and "ERR_ABORTED" not in request.failure:
                self.fail("R1", where, f"petición fallida: {local(request.url)} {request.failure}")

        page.on("console", console)
        page.on("pageerror", lambda error: self.fail("R1", where, f"excepción: {error}"))
        page.on("requestfailed", failed)
        context.on("response", lambda r: r.status >= 400 and self.fail(
            "R1", where, f"HTTP {r.status}: {local(r.url)}"))
        return context, page

    def load(self, page, name):
        page.goto(self.base + name, wait_until="load")
        page.evaluate(SETTLE_JS)

    def vitals(self, name, width, where):
        """Carga normal (con animaciones): R1 y R5."""
        context, page = self.open(width, where)
        page.add_init_script(VITALS_JS)
        self.load(page, name)
        page.wait_for_timeout(2700)  # deja pasar cualquier pintado tardío
        vitals = page.evaluate("window.__vitals")
        if vitals["lcp"] is None:
            self.fail("R5", where, "no se pudo medir el LCP")
        elif vitals["lcp"] >= MAX_LCP_MS:
            self.fail("R5", where, f"LCP {vitals['lcp'] / 1000:.2f} s")
        if vitals["cls"] >= MAX_CLS:
            self.fail("R5", where, f"CLS {vitals['cls']:.3f}")
        page.evaluate(SCROLL_JS)
        page.evaluate(SETTLE_JS)
        context.close()

    def page(self, name, width, where, shot):
        """Estado estable (movimiento reducido): captura, R2, R4 y R3."""
        context, page = self.open(width, where, reduced_motion="reduce")
        self.load(page, name)
        page.evaluate(SCROLL_JS)
        page.wait_for_timeout(300)
        page.evaluate(SETTLE_JS)
        page.screenshot(path=str(shot), full_page=True, animations="disabled", caret="hide")

        if "R2" in self.wanted:
            extra = page.evaluate(
                "document.documentElement.scrollWidth - document.documentElement.clientWidth")
            if extra > 0:
                self.fail("R2", where, f"{extra} px de scroll horizontal")

        if "R4" in self.wanted:
            page.add_script_tag(path=str(AXE_PATH))
            axe = page.evaluate(AXE_JS)
            self.undecided += axe["undecided"]
            for v in axe["violations"]:
                self.fail("R4", where, f"{v['impact']} {v['id']} ({v['count']}): {v['help']}. "
                                       f"Ej.: {' | '.join(v['targets'])}")

        if "R3" in self.wanted:
            for i in range(page.locator(DISCLOSURES).count()):
                self.load(page, name)  # cada desplegable parte de la página limpia
                panel = page.locator(DISCLOSURES).nth(i).evaluate(OPEN_PANEL_JS)
                if panel is None:
                    self.fail("R3", where, f"desplegable {i + 1}: no se encontró su panel")
                    continue
                page.wait_for_timeout(100)
                page.evaluate(SETTLE_JS)
                problems = page.evaluate(CLIPPED_JS)
                if problems:
                    self.fail("R3", where, f"panel {panel}: {'; '.join(problems[:3])}")
        context.close()


def compare(shots):
    """Porcentaje de píxeles distintos de cada captura contra la referencia."""
    from PIL import Image, ImageChops

    results = []
    for shot in shots:
        reference = QA / "baseline" / shot.name
        if not reference.is_file():
            results.append((shot.name, None, "sin referencia"))
            continue
        a = Image.open(reference).convert("RGB")
        b = Image.open(shot).convert("RGB")
        size = (max(a.width, b.width), max(a.height, b.height))
        common = (min(a.width, b.width), min(a.height, b.height))
        # Lo que solo existe en una de las dos cuenta como distinto.
        mask = Image.new("L", size, 255)
        red, green, blue = ImageChops.difference(
            a.crop((0, 0, *common)), b.crop((0, 0, *common))).split()
        difference = ImageChops.lighter(ImageChops.lighter(red, green), blue)
        mask.paste(difference.point(lambda v: 255 if v > NOISE_LEVELS else 0), (0, 0))
        changed = mask.histogram()[255]
        percent = 100 * changed / (size[0] * size[1])
        note = f"{a.width}x{a.height} -> {b.width}x{b.height}" if a.size != b.size else ""
        if changed:
            (QA / "diff").mkdir(parents=True, exist_ok=True)
            canvas = Image.new("RGB", size)
            canvas.paste(b, (0, 0))
            canvas.paste((255, 0, 0), (0, 0), mask)
            canvas.save(QA / "diff" / shot.name)
        results.append((shot.name, percent, note))
    return results


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Comprobaciones en navegador y capturas.")
    parser.add_argument("pages", nargs="*", help="páginas a revisar (por defecto, todas)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--baseline", action="store_true", help="guardar capturas de referencia")
    mode.add_argument("--compare", action="store_true", help="comparar contra la referencia")
    parser.add_argument("--only", help="lista separada por comas, p. ej. R1,R3")
    parser.add_argument("--widths", default=",".join(map(str, WIDTHS)), help="p. ej. 320,390")
    parser.add_argument("--threshold", type=float, default=0.1, help="%% máximo de píxeles distintos")
    parser.add_argument("--root", type=Path, default=REPO / "front")
    args = parser.parse_args()

    wanted = list(CHECKS)
    if args.only is not None:
        wanted = [c.strip().upper() for c in args.only.split(",") if c.strip()]
        if not wanted or any(c not in CHECKS for c in wanted):
            parser.error(f"--only no válido: {args.only!r} (opciones: {', '.join(CHECKS)})")
    try:
        widths = [int(w) for w in args.widths.split(",")]
    except ValueError:
        parser.error(f"--widths no válido: {args.widths!r}")
    root = args.root.resolve()
    available = sorted(p.name for p in root.glob("*.html"))
    pages = [Path(p).name for p in args.pages] or available
    missing = [p for p in pages if p not in available]
    if missing or not pages:
        parser.error(f"no hay páginas {', '.join(missing)} en {root}")

    try:
        from playwright.sync_api import sync_playwright
        if args.compare:
            import PIL  # noqa: F401
    except ImportError as error:
        print(f"Falta {error.name}. Instala: pip install -r tools/requirements-dev.txt")
        return 2
    if args.compare and not (QA / "baseline").is_dir():
        print("No hay referencia en .qa/baseline/. Corre antes con --baseline.")
        return 2
    if "R4" in wanted:
        try:
            ensure_axe()
        except (OSError, RuntimeError) as error:
            print(f"No se pudo preparar axe-core: {error}")
            return 2

    current = QA / "current"
    shutil.rmtree(current, ignore_errors=True)
    shutil.rmtree(QA / "diff", ignore_errors=True)
    current.mkdir(parents=True)
    shots = []
    with serve(root) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True, args=BROWSER_ARGS)
        run = Run(browser, base, wanted)
        for name in pages:
            for width in widths:
                where = f"{name} @{width}"
                print(f"  revisando {where}", file=sys.stderr, flush=True)
                shot = current / f"{Path(name).stem}-{width}.png"
                if {"R1", "R5"} & set(wanted):
                    run.vitals(name, width, where)
                run.page(name, width, where, shot)
                shots.append(shot)
        browser.close()

    failed = []
    for name in wanted:
        found = run.found[name]
        if found:
            failed.append(name)
            print(f"{name} FALLA ({len(found)}): {CHECKS[name]}")
            for where, message in found:
                print(f"  {where}: {message}")
        else:
            print(f"{name} ok: {CHECKS[name]}")
        if name == "R4" and run.undecided:
            print(f"  aviso: en {run.undecided} casos (sumando páginas y anchos) axe no pudo calcular "
                  "el contraste por fondos degradados o translúcidos; revísalos a mano")

    print(f"\n{len(shots)} capturas en .qa/current/")
    if args.baseline:
        (QA / "baseline").mkdir(parents=True, exist_ok=True)
        for shot in shots:
            shutil.copy2(shot, QA / "baseline" / shot.name)
        print(f"Referencia guardada en .qa/baseline/ ({len(shots)} capturas)")
    if args.compare:
        print(f"Comparación con la referencia (máximo {args.threshold} % de píxeles; "
              f"se ignoran cambios de hasta {NOISE_LEVELS} niveles por canal):")
        for shot_name, percent, note in compare(shots):
            ok = percent is not None and percent <= args.threshold
            value = "  --   " if percent is None else f"{percent:6.3f} %"
            print(f"  {'ok   ' if ok else 'FALLA'} {value}  {shot_name} {note}".rstrip())
            if not ok and "capturas" not in failed:
                failed.append("capturas")

    print()
    print(f"Fallan: {', '.join(failed)}" if failed else "Todo en verde.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
