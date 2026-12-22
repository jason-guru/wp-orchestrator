"""Theme/plugin packages, theme analysis, builder and theme adapters, child themes.

Commercial packages are read from wherever the operator keeps them (commercial-assets/ is Git-ignored);
they are inspected safely, extracted to a private temporary directory and installed into the local site.
Only metadata (name, version, SHA-256, licence note) is recorded in project.json, never the package or a key.
"""
import json
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from . import ids
from .errors import ValidationError

ADAPTER_DIR = Path(__file__).resolve().parent.parent / "adapters"
PACKAGE_DIR_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MAX_ZIP_MEMBERS = 20000
MAX_ZIP_BYTES = 512 * 1024 * 1024
MAX_RATIO = 200
HEADER_FIELDS = {
    "theme": ("Theme Name", "Theme URI", "Author", "Version", "Template", "Requires at least", "Tested up to",
              "Requires PHP", "License", "Text Domain", "WC requires at least", "WC tested up to"),
    "plugin": ("Plugin Name", "Plugin URI", "Author", "Version", "Requires at least", "Tested up to", "Requires PHP",
               "License", "Text Domain", "Requires Plugins", "WC requires at least", "WC tested up to"),
}
# Signals in theme/plugin sources, reported (not enforced) by analysis.
SIGNALS = {
    "tgm_plugin_activation": re.compile(r"class[ -]tgm[ -_]plugin[ -_]activation", re.I),
    "customizer": re.compile(r"customize_register"),
    "theme_json": None,
    "block_templates": None,
    "woocommerce_templates": None,
    "license_activation": re.compile(r"(purchase[ _-]?code|license[ _-]?key|envato)", re.I),
    "remote_requests": re.compile(r"wp_remote_(get|post|request)\s*\("),
    "eval_or_base64": re.compile(r"\b(eval|base64_decode)\s*\("),
}


def code_tarball(path, fileobj):
    """gzip tar of a theme/plugin directory, skipping dot-paths and node_modules before any other check (v0.2)."""
    path = Path(path)
    with tarfile.open(fileobj=fileobj, mode='w:gz') as t:
        for p in sorted(path.rglob('*')):
            if any(part.startswith('.') or part == 'node_modules' for part in p.relative_to(path).parts):
                continue
            if p.is_symlink() or (not p.is_file() and not p.is_dir()):
                raise SystemExit('Code contains special file: ' + str(p))
            t.add(p, arcname=str(p.relative_to(path)), recursive=False)


def parse_headers(text, kind):
    out = {}
    for field in HEADER_FIELDS[kind]:
        m = re.search(r"^[ \t/*#@]*" + re.escape(field) + r"\s*:\s*(.+)$", text, re.M | re.I)
        if m:
            out[field] = m.group(1).strip().rstrip("*/").strip()[:200]
    return out


def inspect_zip(path):
    """Validate a theme/plugin ZIP without extracting it. Returns a description or raises ValidationError."""
    path = Path(path)
    if not path.is_file() or path.is_symlink():
        raise ValidationError(f"{path} is not a regular file", code="invalid_package")
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise ValidationError(f"{path.name} is not a ZIP archive", code="invalid_package")
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_MEMBERS:
            raise ValidationError("Package has too many files", code="unsafe_package")
        total = 0
        tops = set()
        names = []
        for i in infos:
            name = i.filename
            if "\\" in name or "\0" in name or name.startswith("/") or re.match(r"^[A-Za-z]:", name):
                raise ValidationError(f"Unsafe path in package: {name!r}", code="unsafe_package")
            parts = PurePosixPath(name).parts
            if ".." in parts:
                raise ValidationError(f"Path traversal in package: {name!r}", code="unsafe_package")
            mode = (i.external_attr >> 16) & 0o170000
            if mode and mode not in (stat.S_IFREG, stat.S_IFDIR):
                raise ValidationError(f"Links or special files are not allowed: {name!r}", code="unsafe_package")
            if i.flag_bits & 0x1:
                raise ValidationError("Encrypted ZIP entries are not supported", code="unsafe_package")
            total += i.file_size
            if total > MAX_ZIP_BYTES or (i.compress_size and i.file_size / max(i.compress_size, 1) > MAX_RATIO
                                         and i.file_size > 10 * 1024 * 1024):
                raise ValidationError("Package too large or suspicious compression ratio", code="unsafe_package")
            if parts and parts[0] == "__MACOSX":
                continue
            tops.add(parts[0])
            names.append(name)
        if len(tops) != 1:
            raise ValidationError(f"Package must contain exactly one top-level folder (found {sorted(tops)[:5]}). "
                                  "Marketplace downloads often wrap the installable ZIP: unpack and pass the inner "
                                  "theme ZIP.", code="invalid_package")
        top = tops.pop()
        if not PACKAGE_DIR_RE.match(top):
            raise ValidationError(f"Unsupported folder name {top!r}", code="invalid_package")
        kind, headers = None, {}
        if f"{top}/style.css" in names:
            h = parse_headers(zf.read(f"{top}/style.css")[:16384].decode("utf-8", "replace"), "theme")
            if h.get("Theme Name"):
                kind, headers = "theme", h
        if not kind:
            for n in names:
                if n.count("/") == 1 and n.endswith(".php"):
                    h = parse_headers(zf.read(n)[:16384].decode("utf-8", "replace"), "plugin")
                    if h.get("Plugin Name"):
                        kind, headers = "plugin", h
                        break
        if not kind:
            raise ValidationError("Not a WordPress theme (style.css with Theme Name) or plugin (PHP file with "
                                  "Plugin Name header)", code="invalid_package")
        signals = {"theme_json": f"{top}/theme.json" in names,
                   "block_templates": any(n.startswith(f"{top}/templates/") and n.endswith(".html") for n in names),
                   "woocommerce_templates": any(n.startswith(f"{top}/woocommerce/") for n in names)}
        php_names = [n for n in names if n.endswith(".php")][:3000]
        for key, rx in SIGNALS.items():
            if rx is None:
                continue
            signals[key] = False
            for n in php_names:
                if rx.search(zf.read(n)[:200000].decode("utf-8", "replace")):
                    signals[key] = True
                    break
    from .protocol import sha256_file
    return {"kind": kind, "slug": top, "headers": headers, "files": len(names), "bytes": total,
            "sha256": sha256_file(path), "signals": signals,
            "child_theme_of": headers.get("Template") if kind == "theme" else None}


def extract_zip(path, dest):
    """Extract a package previously accepted by inspect_zip into dest (regular files and folders only)."""
    info = inspect_zip(path)
    dest = Path(dest)
    with zipfile.ZipFile(path) as zf:
        for i in zf.infolist():
            parts = PurePosixPath(i.filename).parts
            if not parts or parts[0] == "__MACOSX":
                continue
            out = dest.joinpath(*parts)
            if i.is_dir():
                out.mkdir(parents=True, exist_ok=True)
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(i) as src, open(out, "xb") as dst:
                shutil.copyfileobj(src, dst)
    return info, dest / info["slug"]


def in_tracked_repo(root, path):
    """True when `path` is inside the repository and NOT ignored (so it could be committed)."""
    root, path = Path(root).resolve(), Path(path).resolve()
    try:
        path.relative_to(root)
    except ValueError:
        return False
    r = subprocess.run(["git", "-C", str(root), "check-ignore", "-q", str(path)], capture_output=True)
    return r.returncode == 1


def analyse_source(folder, kind):
    """Analysis of an unpacked theme/plugin directory (local site files or project sources)."""
    folder = Path(folder)
    main = folder / "style.css" if kind == "theme" else next(
        (p for p in sorted(folder.glob("*.php")) if "Plugin Name" in p.read_text(errors="replace")[:8192]), None)
    headers = parse_headers(main.read_text(errors="replace")[:16384], kind) if main else {}
    php = sorted(folder.rglob("*.php"))[:3000]
    signals = {"theme_json": (folder / "theme.json").is_file(),
               "block_templates": any((folder / "templates").glob("*.html")),
               "woocommerce_templates": (folder / "woocommerce").is_dir()}
    for key, rx in SIGNALS.items():
        if rx is not None:
            signals[key] = any(rx.search(p.read_text(errors="replace")[:200000]) for p in php)
    return {"kind": kind, "slug": folder.name, "headers": headers, "signals": signals,
            "architecture": ("block" if signals["theme_json"] and signals["block_templates"] else
                             "hybrid" if signals["theme_json"] else "classic") if kind == "theme" else None}


# ---------------------------------------------------------------- adapters

def load_adapters(kind):
    d = ADAPTER_DIR / kind
    out = {}
    for p in sorted(d.glob("*.json")):
        data = json.loads(p.read_text())
        if data.get("name") != p.stem:
            raise ValidationError(f"{p}: name must match the file name")
        out[p.stem] = data
    return out


def adapter(kind, name):
    adapters = load_adapters(kind)
    if name not in adapters:
        raise ValidationError(f"Unknown {kind[:-1]} adapter {name!r}; known: {', '.join(sorted(adapters))}",
                              code="unknown_adapter")
    return adapters[name]


def detect_builders(plugins, themes):
    """Builders present on a site, from plugin/theme slugs (WP-CLI lists)."""
    present = {p.get("name") for p in plugins} | {t.get("name") for t in themes}
    found = []
    for name, a in load_adapters("builders").items():
        if present & set(a.get("detect", [])):
            found.append(name)
    return found


# ---------------------------------------------------------------- child themes

CHILD_STYLE = """/*
Theme Name: {name}
Template: {parent}
Version: 0.1.0
Description: Child theme of {parent} for {slug}. Customize through hooks, filters, template overrides
 and theme.json/customizer settings; never edit the parent theme.
License: GNU General Public License v2 or later
License URI: https://www.gnu.org/licenses/gpl-2.0.html
Text Domain: {child}
*/
"""
CHILD_FUNCTIONS = """<?php
/**
 * {name} — child theme of {parent}.
 *
 * Parent theme files are never modified. Put changes here (hooks/filters), in template overrides
 * copied into this folder, or in theme.json / customizer settings.
 */

if ( ! defined( 'ABSPATH' ) ) {{
	exit;
}}

add_action(
	'wp_enqueue_scripts',
	static function () {{
		$parent = wp_get_theme( get_template() );
		wp_enqueue_style( '{parent}-parent', get_template_directory_uri() . '/style.css', array(), $parent->get( 'Version' ) );
		wp_enqueue_style( '{child}', get_stylesheet_uri(), array( '{parent}-parent' ), wp_get_theme()->get( 'Version' ) );
	}}
);
"""


def scaffold_child_theme(project_dir, parent, child=None, name=None, slug="site"):
    ids.validate_component(parent)
    child = child or f"{parent}-child"
    ids.validate_component(child)
    target = Path(project_dir) / child
    if target.exists():
        raise ValidationError(f"{target} already exists", code="exists")
    target.mkdir()
    name = name or f"{parent.replace('-', ' ').title()} Child"
    if re.search(r"[\r\n*]|\*/", name):
        raise ValidationError("Child theme name may not contain newlines or comment markers")
    (target / "style.css").write_text(CHILD_STYLE.format(name=name, parent=parent, child=child, slug=slug))
    (target / "functions.php").write_text(CHILD_FUNCTIONS.format(name=name, parent=parent, child=child))
    return target
