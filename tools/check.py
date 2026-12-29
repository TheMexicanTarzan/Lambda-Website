#!/usr/bin/env python3
"""Comprobaciones estáticas de front/ (C1 a C10). Solo biblioteca estándar.

Uso:
  python tools/check.py                    todo el sitio
  python tools/check.py --only C1,C4       solo esas comprobaciones
  python tools/check.py index.html         solo hallazgos de esos archivos
  python tools/check.py --root otra/front  revisar otra carpeta

Sale con 0 si todo pasa, 1 si algo falla y 2 si el uso es incorrecto.
"""
import argparse
import html
import os
import posixpath
import re
import sys
import unicodedata
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

TOOLS = Path(__file__).resolve().parent
DEFAULT_ROOT = TOOLS.parent / "front"
SITE_HOSTS = {"lambda-ds.com", "www.lambda-ds.com"}

TEXT_EXT = {".html", ".css", ".js", ".svg", ".json", ".txt", ".xml", ".webmanifest"}
EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF]")
ENTITY = re.compile(r"&#(?:x([0-9a-fA-F]+)|([0-9]+));")
MAX_PAGE_BYTES = 220 * 1024
MAX_JS_BYTES = 15 * 1024

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
        "meta", "source", "track", "wbr"}
# Elementos que no parten una frase: su texto se une con el que los rodea.
INLINE = {"a", "abbr", "b", "bdi", "bdo", "cite", "code", "data", "dfn", "em",
          "i", "kbd", "mark", "q", "s", "samp", "small", "span", "strong",
          "sub", "sup", "time", "u", "var", "wbr", "tspan"}
HIDDEN = {"script", "style", "template"}


class Page(HTMLParser):
    """Recorre un HTML y guarda elementos, texto visible y scripts en línea."""

    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.tags = []          # (etiqueta, atributos, línea)
        self.blocks = []        # texto visible: [(carácter, línea)]
        self.titles = []        # <title> de la página
        self.scripts = []       # JavaScript en línea
        self.styles = []        # CSS en línea
        self._block = []
        self._stack = []
        self.feed(source)
        self.close()
        self._flush()

    def _flush(self):
        if any(not c.isspace() for c, _ in self._block):
            self.blocks.append(self._block)
        self._block = []

    def handle_starttag(self, tag, attrs):
        attrs = {k: (v if v is not None else "") for k, v in attrs}
        self.tags.append((tag, attrs, self.getpos()[0]))
        if tag not in INLINE:
            self._flush()
        if tag not in VOID:
            self._stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag not in INLINE:
            self._flush()
        if tag in self._stack:
            while self._stack.pop() != tag:
                pass

    def handle_data(self, data):
        line = self.getpos()[0]
        current = self._stack[-1] if self._stack else ""
        if current == "script":
            self.scripts.append(data)
            return
        if current == "style":
            self.styles.append(data)
            return
        if HIDDEN.intersection(self._stack):
            return
        chars = []
        for ch in data:
            chars.append((ch, line))
            if ch == "\n":
                line += 1
        if current == "title" and "svg" not in self._stack:
            self.titles.append(chars)
        else:
            self._block.extend(chars)


def squash(chars):
    """Colapsa los espacios y devuelve (texto, línea de cada carácter)."""
    out, lines = [], []
    for ch, line in chars:
        if ch.isspace():
            if not out or out[-1] == " ":
                continue
            ch = " "
        out.append(ch)
        lines.append(line)
    return "".join(out).rstrip(), lines


class Site:
    def __init__(self, root):
        self.root = root.resolve()
        self.files = sorted(
            p.relative_to(self.root).as_posix()
            for p in self.root.rglob("*") if p.is_file())
        self.fileset = set(self.files)
        self.pages_html = [f for f in self.files if f.endswith(".html")]
        self._text, self._page = {}, {}

    def text(self, rel):
        if rel not in self._text:
            raw = (self.root / rel).read_bytes()
            self._text[rel] = raw.decode("utf-8-sig", errors="replace").replace("\r\n", "\n")
        return self._text[rel]

    def page(self, rel):
        if rel not in self._page:
            self._page[rel] = Page(self.text(rel))
        return self._page[rel]

    def label(self, rel):
        return f"{self.root.name}/{rel}"


def line_of(text, pos):
    return text.count("\n", 0, pos) + 1


def strip_css_comments(css):
    return re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group().count("\n"), css, flags=re.S)


# --------------------------------------------------------------------------
# Referencias a archivos y anclas (C4 y C10)

CSS_URL = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^)"'\s]+))\s*\)""", re.I)
CSS_IMPORT = re.compile(r"""@import\s+(?:"([^"]*)"|'([^']*)')""", re.I)


def css_refs(css):
    css = strip_css_comments(css)
    for pattern in (CSS_URL, CSS_IMPORT):
        for m in pattern.finditer(css):
            yield next(g for g in m.groups() if g is not None), line_of(css, m.start())


def srcset_urls(value):
    return [part.split()[0] for part in value.split(",") if part.split()]


def html_refs(page):
    """(url, línea, se carga con la página, etiqueta) de cada referencia."""
    for tag, attrs, line in page.tags:
        rel = attrs.get("rel", "").lower().split()
        for name in ("href", "xlink:href", "src", "poster", "action", "data"):
            if name not in attrs:
                continue
            if tag == "link":
                loads = bool({"stylesheet", "preload", "modulepreload", "manifest"} & set(rel))
            elif tag in ("a", "area", "form"):
                loads = False
            else:
                loads = True
            yield attrs[name], line, loads, tag
        for name in ("srcset", "imagesrcset"):
            for url in srcset_urls(attrs.get(name, "")):
                yield url, line, True, tag
        if "style" in attrs:
            for url, _ in css_refs(attrs["style"]):
                yield url, line, True, tag
        if tag == "meta":
            key = (attrs.get("property") or attrs.get("name") or "").lower()
            if key in ("og:image", "twitter:image", "og:url") and attrs.get("content"):
                yield attrs["content"], line, False, tag
    for css in page.styles:
        for url, line in css_refs(css):
            yield url, line, True, "style"


def resolve(site, base, url):
    """Devuelve (ruta relativa a la raíz, fragmento, problema) o None si es externa."""
    url = url.strip()
    if not url:
        return (base, "", "referencia vacía")
    parts = urlsplit(url)
    if parts.scheme in ("http", "https") or url.startswith("//"):
        if (parts.hostname or "") not in SITE_HOSTS:
            return None
        path, problem = parts.path.lstrip("/") or "index.html", ""
    elif parts.scheme:
        return None  # mailto:, tel:, data:
    else:
        path, problem = parts.path, ""
        if path.startswith("/"):
            problem = "ruta absoluta (las rutas deben ser relativas)"
            path = path.lstrip("/") or "index.html"
        elif path:
            path = posixpath.join(posixpath.dirname(base), path)
        else:
            path = base
    path = posixpath.normpath(unquote(path))
    if path == ".":
        path = "index.html"
    elif (site.root / path).is_dir():
        path = posixpath.join(path, "index.html")
    return path, unquote(parts.fragment), problem


def anchors(site, rel):
    if rel.endswith(".html"):
        tags = site.page(rel).tags
        found = {a["id"] for _, a, _ in tags if a.get("id")}
        return found | {a["name"] for t, a, _ in tags if t == "a" and a.get("name")}
    return {m.group(2) for m in re.finditer(r"""\sid\s*=\s*(["'])(.*?)\1""", site.text(rel))}


# --------------------------------------------------------------------------
# Comprobaciones. Cada una devuelve [(archivo, línea, mensaje)].

def c1_emojis(site):
    """sin emojis"""
    out = []
    for rel in site.files:
        if Path(rel).suffix.lower() not in TEXT_EXT:
            continue
        for n, line in enumerate(site.text(rel).split("\n"), 1):
            found = [m.group() for m in EMOJI.finditer(line)]
            for m in ENTITY.finditer(line):
                code = int(m.group(1), 16) if m.group(1) else int(m.group(2))
                if code <= 0x10FFFF and EMOJI.match(chr(code)):
                    found.append(chr(code))
            for ch in found:
                out.append((rel, n, f"emoji {ch} U+{ord(ch):04X} {unicodedata.name(ch, '')}"))
    return out


def load_banned():
    path = TOOLS / "banned.txt"
    patterns = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            patterns.append((line, re.compile(line, re.I)))
    return patterns


def c2_banned(site):
    """sin frases vetadas"""
    patterns, out = load_banned(), []
    for rel in site.pages_html:
        page = site.page(rel)
        texts = [("texto", squash(b)) for b in page.blocks]
        texts += [("<title>", squash(t)) for t in page.titles]
        for tag, attrs, line in page.tags:
            if tag == "meta" and attrs.get("content"):
                key = attrs.get("name") or attrs.get("property") or "?"
                texts.append((f"meta {key}", squash([(c, line) for c in attrs["content"]])))
        for where, (text, lines) in texts:
            for source, pattern in patterns:
                for m in pattern.finditer(unicodedata.normalize("NFC", text)):
                    line = lines[min(m.start(), len(lines) - 1)]
                    out.append((rel, line, f'frase vetada "{m.group()}" en {where} (/{source}/)'))
    return sorted(out, key=lambda f: (f[0], f[1]))


def c3_dashes(site):
    """sin guiones largos"""
    out = []
    for rel in site.pages_html:
        page = site.page(rel)
        for where, blocks in (("texto", page.blocks), ("<title>", page.titles)):
            for block in blocks:
                text, lines = squash(block)
                for m in re.finditer("\u2014", text):
                    context = text[max(0, m.start() - 25):m.end() + 25]
                    out.append((rel, lines[m.start()], f'guion largo en {where}: "{context}"'))
    return out


def c4_links(site):
    """enlaces, recursos y anclas existen"""
    refs = []
    for rel in site.files:
        if rel.endswith((".html", ".svg")):
            refs += [(rel, url, line) for url, line, _, _ in html_refs(site.page(rel))]
        elif rel.endswith(".css"):
            refs += [(rel, url, line) for url, line in css_refs(site.text(rel))]
    out = []
    for rel, url, line in refs:
        if url.strip() == "#":
            continue  # lo reporta C5
        target = resolve(site, rel, url)
        if target is None:
            continue
        path, fragment, problem = target
        if problem:
            out.append((rel, line, f'"{url}": {problem}'))
        if path not in site.fileset:
            # Se compara con mayúsculas exactas: GitHub Pages las distingue.
            out.append((rel, line, f'"{url}": no existe {path}'))
        elif fragment and path.endswith((".html", ".svg")) and fragment not in anchors(site, path):
            out.append((rel, line, f'"{url}": no hay id="{fragment}" en {path}'))
    return out


def c5_attributes(site):
    """sin href="#", onclick= ni style="""
    out = []
    for rel in site.pages_html:
        for tag, attrs, line in site.page(rel).tags:
            if attrs.get("href", "").strip() == "#":
                out.append((rel, line, f'<{tag}> con href="#"'))
            for name in ("onclick", "style"):
                if name in attrs:
                    out.append((rel, line, f"<{tag}> con {name}="))
    return out


def chrome_block(text, name):
    found = re.findall(
        rf"<!--\s*chrome:{name}\s*-->(.*?)<!--\s*/chrome:{name}\s*-->", text, re.S)
    return found


def normalize_chrome(block):
    block = re.sub(r"""\s+aria-current(\s*=\s*("[^"]*"|'[^']*'|[^\s>]+))?""", "", block)
    block = re.sub(r"\s+", " ", block)
    return re.sub(r"\s*(/?>)", r"\1", re.sub(r">\s+<", "><", block)).strip()


def c6_chrome(site):
    """cabecera y pie idénticos"""
    out = []
    for name in ("header", "footer"):
        first = None
        for rel in site.pages_html:
            blocks = chrome_block(site.text(rel), name)
            if len(blocks) != 1 or not blocks[0].strip():
                out.append((rel, 1, f"se esperaba un bloque <!-- chrome:{name} --> y hay {len(blocks)}"))
                continue
            block = normalize_chrome(blocks[0])
            if first is None:
                first = (rel, block)
            elif block != first[1]:
                a, b = first[1], block
                i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
                start = site.text(rel).find(f"chrome:{name}")
                out.append((rel, line_of(site.text(rel), start),
                            f'chrome:{name} distinto de {first[0]} cerca de "{b[max(0, i - 30):i + 40]}"'))
    return out


def c7_head(site):
    """estructura y <head> de cada página"""
    out = []
    for rel in site.pages_html:
        tags = site.page(rel).tags
        for name in ("h1", "main"):
            count = sum(t == name for t, _, _ in tags)
            if count != 1:
                out.append((rel, 1, f"se esperaba un <{name}> y hay {count}"))
        lang = next((a.get("lang", "") for t, a, _ in tags if t == "html"), "")
        if lang != "es-MX":
            out.append((rel, 1, f'lang="{lang}", se esperaba "es-MX"'))
        metas = [a for t, a, _ in tags if t == "meta" and a.get("content", "").strip()]
        if not any(a.get("name", "").lower() == "description" for a in metas):
            out.append((rel, 1, "falta la meta descripción"))
        for prop in ("og:title", "og:image"):
            if not any(a.get("property") == prop for a in metas):
                out.append((rel, 1, f"falta {prop}"))
        if not any(t == "link" and "icon" in a.get("rel", "").lower().split() and a.get("href")
                   for t, a, _ in tags):
            out.append((rel, 1, 'falta <link rel="icon">'))
    return out


def c8_colors(site):
    """sin hexadecimales fuera de css/tokens.css"""
    out = []
    hexcolor = re.compile(r"#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})(?![\w-])")
    for rel in site.files:
        if not rel.endswith(".css") or rel == "css/tokens.css":
            continue
        css = strip_css_comments(site.text(rel))
        # Se quitan cadenas y url() sin mover las líneas.
        blank = lambda m: re.sub(r"[^\n]", " ", m.group())
        css = re.sub(r""""(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'""", blank, css)
        css = re.sub(r"url\([^)]*\)", blank, css)
        for m in re.finditer(r"([^{};]*)([{};]|$)", css):
            chunk, end = m.group(1), m.group(2)
            if end == "{" or ":" not in chunk:
                continue  # selector, no declaración
            colon = chunk.index(":")
            for c in hexcolor.finditer(chunk, colon):
                out.append((rel, line_of(css, m.start(1) + c.start()), f"color {c.group()}"))
    return out


def c9_images(site):
    """<img> con width, height y alt"""
    out = []
    for rel in site.pages_html:
        for tag, attrs, line in site.page(rel).tags:
            if tag != "img":
                continue
            missing = [n for n in ("width", "height") if not attrs.get(n)]
            if "alt" not in attrs:
                missing.append("alt")
            if missing:
                out.append((rel, line, f'<img src="{attrs.get("src", "")}"> sin {", ".join(missing)}'))
    return out


def loaded_files(site, page_rel):
    """Archivos locales que carga una página, siguiendo CSS y SVG."""
    seen, queue = {page_rel}, []

    def add(base, url):
        target = resolve(site, base, url)
        if target and target[0] in site.fileset and target[0] not in seen:
            if posixpath.basename(target[0]) != "og.png":
                seen.add(target[0])
                queue.append(target[0])

    for url, _, loads, _ in html_refs(site.page(page_rel)):
        if loads:
            add(page_rel, url)
    while queue:
        rel = queue.pop()
        if rel.endswith(".css"):
            for url, _ in css_refs(site.text(rel)):
                add(rel, url)
        elif rel.endswith(".js"):
            # import estático o dinámico entre módulos propios
            for m in re.finditer(r"""(?:\bfrom|\bimport)\s*\(?\s*["'](\.{1,2}/[^"']+)["']""",
                                 site.text(rel)):
                add(rel, m.group(1))
    return seen


def c10_weight(site, report=None):
    """peso por página (220 KB; JavaScript 15 KB)"""
    out = []
    for rel in site.pages_html:
        files = loaded_files(site, rel)
        size = {f: (site.root / f).stat().st_size for f in files}
        total = sum(size.values())
        js = sum(n for f, n in size.items() if f.endswith(".js"))
        js += sum(len(s.encode("utf-8")) for s in site.page(rel).scripts)
        if report is not None:
            report.append((rel, f"{total / 1024:.1f} KB en total, {js / 1024:.1f} KB de JavaScript"))
        if total > MAX_PAGE_BYTES:
            out.append((rel, 1, f"{total / 1024:.1f} KB de recursos, máximo 220"))
        if js > MAX_JS_BYTES:
            out.append((rel, 1, f"{js / 1024:.1f} KB de JavaScript, máximo 15"))
    return out


CHECKS = {
    "C1": c1_emojis, "C2": c2_banned, "C3": c3_dashes, "C4": c4_links,
    "C5": c5_attributes, "C6": c6_chrome, "C7": c7_head, "C8": c8_colors,
    "C9": c9_images, "C10": c10_weight,
}


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Comprobaciones estáticas de front/.")
    parser.add_argument("files", nargs="*", help="limitar los hallazgos a estos archivos")
    parser.add_argument("--only", help="lista separada por comas, p. ej. C1,C4")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    args = parser.parse_args()

    if not args.root.is_dir():
        parser.error(f"no existe la carpeta {args.root}")
    wanted = list(CHECKS)
    if args.only is not None:
        wanted = [c.strip().upper() for c in args.only.split(",") if c.strip()]
        unknown = [c for c in wanted if c not in CHECKS]
        if unknown or not wanted:
            parser.error(f"--only no válido: {args.only!r} (opciones: {', '.join(CHECKS)})")
    site = Site(args.root)
    if not site.pages_html:
        parser.error(f"no hay HTML en {args.root}")

    selected = set()
    for name in args.files:
        rel = name.replace(os.sep, "/")
        rel = rel[len(site.root.name) + 1:] if rel.startswith(site.root.name + "/") else rel
        if rel not in site.fileset:
            parser.error(f"no existe {name} en {args.root}")
        selected.add(rel)

    failed = []
    for name in wanted:
        check = CHECKS[name]
        report = []
        found = check(site, report) if name == "C10" else check(site)
        if selected:
            found = [f for f in found if f[0] in selected]
        title = html.unescape(check.__doc__)
        if found:
            failed.append(name)
            print(f"{name} FALLA ({len(found)}): {title}")
            for rel, line, message in found:
                print(f"  {site.label(rel)}:{line}: {message}")
        else:
            print(f"{name} ok: {title}")
        for rel, message in report:
            if not selected or rel in selected:
                print(f"  ({site.label(rel)}: {message})")

    print()
    print(f"Fallan: {', '.join(failed)}" if failed else "Todo en verde.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
