"""Project resolution and classification.

A project is a folder named after its slug in exactly one workspace:

    projects/<site-slug>/   portfolio (tracked by this repository, fictional data, CI-eligible)
    clients/<site-slug>/    private client work (ignored by this repository, never in its CI)

The folder location *is* the classification. `project.json` records it as well; when both disagree
the project is refused, so nothing (an import, a copied folder, a hand edit) silently changes
privacy. v0.2 portfolio folders without `project.json` are inferred from their contents.
"""
import datetime
import json
import re
from pathlib import Path

from . import ids
from .errors import ConflictError, NotFoundError, ValidationError

WORKSPACES = {"portfolio": "projects", "private": "clients"}
MANIFEST_CLASSIFICATION = {"portfolio": "portfolio", "private": "private-staging"}
PROJECT_FILE = "project.json"
SCHEMA = 1
DEFAULT_PHP_RUNTIME = "8.5"
SUPPORTED_PHP_RUNTIMES = ("8.5", "8.4", "8.3", "8.2")
KNOWN_KEYS = {"schema", "slug", "classification", "title", "created_at", "local", "requirements", "components",
              "dependencies", "builder", "deploy"}
_THEME_HEADER = re.compile(r"^[ \t/*#@]*Theme Name\s*:", re.M | re.I)
_PLUGIN_HEADER = re.compile(r"^[ \t/*#@]*Plugin Name\s*:", re.M | re.I)


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _head(path, n=8192):
    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            return f.read(n)
    except OSError:
        return ""


def detect_components(folder):
    """Theme and plugin source directories directly inside a project folder."""
    themes, plugins = [], []
    for d in sorted(p for p in folder.iterdir() if p.is_dir() and not p.is_symlink()):
        if not ids.COMPONENT_RE.match(d.name):
            continue
        if (d / "style.css").is_file() and _THEME_HEADER.search(_head(d / "style.css")):
            themes.append(d.name)
        elif any(_PLUGIN_HEADER.search(_head(f)) for f in sorted(d.glob("*.php"))):
            plugins.append(d.name)
    return {"themes": themes, "plugins": plugins, "mu_plugins": False}


class Project:
    def __init__(self, root, slug, classification, data, legacy=False):
        self.root = Path(root)
        self.slug = slug
        self.classification = classification
        self.data = data
        self.legacy = legacy

    @property
    def path(self):
        return self.root / WORKSPACES[self.classification] / self.slug

    @property
    def private(self):
        return self.classification == "private"

    @property
    def manifest_classification(self):
        return MANIFEST_CLASSIFICATION[self.classification]

    @property
    def php_runtime(self):
        return (self.data.get("local") or {}).get("php") or DEFAULT_PHP_RUNTIME

    @property
    def components(self):
        c = self.data.get("components")
        return c if c else detect_components(self.path)

    @property
    def requirements(self):
        r = {"php": ">=8.2", "mysql": ">=8.0", "php_extensions": ["mysqli"]}
        r.update(self.data.get("requirements") or {})
        return r

    @property
    def dependencies(self):
        return list(self.data.get("dependencies") or [])

    def summary(self):
        return {"slug": self.slug, "classification": self.classification, "path": str(self.path.relative_to(self.root)),
                "php_runtime": self.php_runtime, "builder": self.data.get("builder"), "legacy": self.legacy,
                "components": self.components, "dependencies": len(self.dependencies)}

    def save(self):
        if self.legacy:
            raise ValidationError("Refusing to rewrite a legacy project; create project.json explicitly first")
        _write_json(self.path / PROJECT_FILE, self.data)


def _write_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def _load(root, slug, classification):
    folder = root / WORKSPACES[classification] / slug
    if folder.is_symlink():
        raise ValidationError(f"{folder} is a symlink; projects must be real directories", code="unsafe_project")
    pf = folder / PROJECT_FILE
    if not pf.exists():
        if classification == "private":
            raise ValidationError(f"Private project {slug} has no {PROJECT_FILE}", code="invalid_project")
        return Project(root, slug, classification, {"schema": SCHEMA, "slug": slug, "classification": classification},
                       legacy=True)
    try:
        data = json.loads(pf.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ValidationError(f"{pf} is not valid JSON: {e}", code="invalid_project")
    if not isinstance(data, dict) or set(data) - KNOWN_KEYS:
        raise ValidationError(f"{pf} has unknown keys: {sorted(set(data) - KNOWN_KEYS)}", code="invalid_project")
    if data.get("slug") != slug:
        raise ValidationError(f"{pf} names slug {data.get('slug')!r}, folder is {slug!r}", code="invalid_project")
    if data.get("classification") != classification:
        raise ConflictError(
            f"{pf} says classification {data.get('classification')!r} but the project lives in "
            f"{WORKSPACES[classification]}/. Classification changes are never automatic: move the folder and edit "
            f"{PROJECT_FILE} deliberately (see docs/projects.md).", code="classification_mismatch")
    php = (data.get("local") or {}).get("php")
    if php and php not in SUPPORTED_PHP_RUNTIMES:
        raise ValidationError(f"{pf}: unsupported local PHP runtime {php!r}", code="invalid_project")
    return Project(root, slug, classification, data)


def scan(root):
    """All projects in both workspaces. Duplicate slugs are an error, never resolved by preference."""
    root = Path(root)
    found = {}
    for classification, ws in WORKSPACES.items():
        d = root / ws
        if not d.is_dir():
            continue
        for p in sorted(d.iterdir()):
            if not p.is_dir() or p.name.startswith(".") or not ids.LEGACY_SLUG_RE.match(p.name):
                continue
            found.setdefault(p.name, []).append(classification)
    return found


def resolve(root, slug):
    ids.validate_existing_slug(slug)
    places = scan(root).get(slug, [])
    if len(places) > 1:
        raise ConflictError(f"Slug {slug!r} exists in both projects/ and clients/; resolve the duplicate manually",
                            code="duplicate_slug")
    if not places:
        raise NotFoundError(f"No project {slug!r} in projects/ or clients/", code="project_not_found")
    return _load(Path(root), slug, places[0])


def resolve_optional(root, slug):
    try:
        return resolve(root, slug)
    except NotFoundError:
        return None


def all_projects(root):
    out = []
    for slug, places in sorted(scan(root).items()):
        if len(places) > 1:
            raise ConflictError(f"Slug {slug!r} exists in both projects/ and clients/", code="duplicate_slug")
        out.append(_load(Path(root), slug, places[0]))
    return out


HANDOFF_TEMPLATE = """# Handoff: {slug}

Keep this file current whenever work pauses or moves between Claude Code and Codex.
No credentials, customer data or database contents.

## Requirements
- Brief: brief.md

## Architecture decisions
-

## Completed work
-

## Pending tasks
-

## Modified files
-

## Test evidence
(Commands actually run, with results and dates. Mark anything not run as "not run".)

## Known issues
-

## Deployment status
- Not deployed.
"""

BRIEF_TEMPLATE = """# Brief: {slug}

Classification: {classification}

## Goals

## Audience

## Pages and features

## Client hosting requirements
(PHP version, MySQL/MariaDB version, hosting type, access available. Decide before choosing themes,
plugins or PHP language features.)

## Theme / builder / licensing

## Acceptance criteria
"""


def create(root, slug, classification, *, title=None, php=None, builder=None, extra=None):
    """Scaffold a new project folder. Never touches an existing folder."""
    root = Path(root)
    ids.validate_slug(slug)
    if classification not in WORKSPACES:
        raise ValidationError(f"Unknown classification {classification!r}")
    places = scan(root).get(slug, [])
    if places:
        raise ConflictError(f"Project {slug!r} already exists in {WORKSPACES[places[0]]}/", code="duplicate_slug")
    if php and php not in SUPPORTED_PHP_RUNTIMES:
        raise ValidationError(f"Unsupported PHP runtime {php!r}; choose one of {', '.join(SUPPORTED_PHP_RUNTIMES)}")
    ws = root / WORKSPACES[classification]
    ws.mkdir(exist_ok=True)
    if classification == "private":
        ws.chmod(0o700)
    folder = ws / slug
    folder.mkdir()
    if classification == "private":
        folder.chmod(0o700)
    data = {"schema": SCHEMA, "slug": slug, "classification": classification, "title": title or slug,
            "created_at": now_iso(), "local": {"php": php or DEFAULT_PHP_RUNTIME},
            # An explicit runtime means "this is what the client's hosting provides": require it.
            "requirements": {"php": f">={php}" if php else ">=8.2", "mysql": ">=8.0",
                             "php_extensions": ["mysqli"]},
            "components": {"themes": [], "plugins": [], "mu_plugins": False},
            "dependencies": [], "builder": builder,
            "deploy": {"contains_personal_data": classification == "private"}}
    if extra:
        data.update(extra)
    _write_json(folder / PROJECT_FILE, data)
    (folder / "handoff.md").write_text(HANDOFF_TEMPLATE.format(slug=slug), encoding="utf-8")
    (folder / "brief.md").write_text(BRIEF_TEMPLATE.format(slug=slug, classification=classification), encoding="utf-8")
    return _load(root, slug, classification)
