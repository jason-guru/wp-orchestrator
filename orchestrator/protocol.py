"""The bundle format (protocol `whm-deployment` 1.0, docs/bundle-format.md): archives, manifests, validation.

Schemas live in schemas/whm-deployment/1.0. Bundles are validated locally with the same rules a
receiving host applies, so mistakes are caught before a bundle leaves the machine. A host's response
(parse_response) is the only evidence that a deployment happened.
"""
import datetime
import gzip
import hashlib
import io
import json
import os
import re
import secrets
import tarfile
from pathlib import Path, PurePosixPath

from . import GENERATOR, ids, jsonschema_lite
from .errors import ValidationError

PROTOCOL = "whm-deployment"
SCHEMA_VERSION = "1.0"
MODES = ("fresh", "code-only", "full-replace")
V1_NAMES = ("manifest.json", "wordpress-files.tar.gz", "database.sql", "requirements.json", "checksums.sha256")
SKIP_ROOT_FILES = {"wp-config.php", ".maintenance"}
EXCLUDE_DIRS = ("wp-content/cache", "wp-content/upgrade", "wp-content/upgrade-temp-backup")
ROOT_CORE_FILE_RE = re.compile(r"^[A-Za-z0-9._-]+\.(php|txt|html)$")
LIMITS = {"max_members": 200000, "max_total_bytes": 4096 * 1024 * 1024, "max_file_bytes": 1024 * 1024 * 1024,
          "max_path": 1024}
# Statements the server's SQL scanner refuses outright (a fast local pre-check, not a full parser).
FORBIDDEN_SQL = re.compile(
    rb"^\s*(USE\s|GRANT\s|CREATE\s+(DATABASE|USER|TRIGGER|PROCEDURE|FUNCTION|VIEW|EVENT|DEFINER)|DELIMITER\s|"
    rb"CREATE\s+DEFINER|/\*!50017\s+DEFINER|/\*!50013\s+DEFINER|SET\s+@@GLOBAL\.GTID_PURGED|"
    rb"SET\s+@@SESSION\.SQL_LOG_BIN|CHANGE\s+(MASTER|REPLICATION))", re.I)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc)


def new_deployment_id(slug):
    return f"dep-{utc_now().strftime('%Y%m%dT%H%M%S')}-{secrets.token_hex(3)}"


# ---------------------------------------------------------------- archives

def normalize(name, max_path=LIMITS["max_path"]):
    if not isinstance(name, str) or "\x00" in name or "\\" in name:
        raise ValidationError(f"Illegal characters in archive member {name!r}", code="unsafe_archive")
    if name.startswith("/"):
        raise ValidationError(f"Absolute path in archive: {name!r}", code="unsafe_archive")
    while name.startswith("./"):
        name = name[2:]
    name = name.rstrip("/")
    if name in ("", "."):
        return ""
    if len(name.encode()) > max_path:
        raise ValidationError(f"Archive path too long: {name[:80]!r}", code="unsafe_archive")
    parts = name.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ValidationError(f"Illegal path component in {name!r}", code="unsafe_archive")
    return "/".join(parts)


def scope_allows(path, is_dir, scope):
    """Whether an archive path is inside the declared code scope (same rule receiving hosts apply)."""
    if scope is None:
        return True
    parts = path.split("/")
    if parts[0] == "wp-content":
        if len(parts) == 1:
            return is_dir
        if parts[1] in ("themes", "plugins"):
            if len(parts) == 2:
                return is_dir
            return parts[2] in scope.get(parts[1], [])
        if parts[1] == "mu-plugins":
            return bool(scope.get("mu_plugins"))
        return False
    if scope.get("core"):
        if parts[0] in ("wp-admin", "wp-includes"):
            return True
        if len(parts) == 1 and not is_dir and ROOT_CORE_FILE_RE.match(path):
            return True
    return False


class _Writer:
    """Deterministic tar.gz writer: root-owned, normalised modes, mtime-free gzip header."""

    def __init__(self, out_path):
        self.raw = open(out_path, "xb")
        self.gz = gzip.GzipFile(filename="", fileobj=self.raw, mode="wb", mtime=0)
        self.tar = tarfile.open(fileobj=self.gz, mode="w", format=tarfile.PAX_FORMAT)
        self.dirs = set()

    def _info(self, name, is_dir, size=0, mtime=0):
        info = tarfile.TarInfo(name)
        info.type = tarfile.DIRTYPE if is_dir else tarfile.REGTYPE
        info.mode = 0o755 if is_dir else 0o644
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        info.size = 0 if is_dir else size
        info.mtime = int(mtime) if mtime and mtime > 0 else 0
        return info

    def add_dir(self, name):
        parts = name.split("/")
        for i in range(1, len(parts) + 1):
            d = "/".join(parts[:i])
            if d not in self.dirs:
                self.dirs.add(d)
                self.tar.addfile(self._info(d, True))

    def add_file(self, name, fileobj, size, mtime=0):
        if "/" in name:
            self.add_dir(name.rsplit("/", 1)[0])
        self.tar.addfile(self._info(name, False, size, mtime), fileobj)

    def close(self):
        self.tar.close()
        self.gz.close()
        self.raw.close()


def _excluded(path, exclude_dirs):
    return any(path == d or path.startswith(d + "/") for d in exclude_dirs)


def repack(stream, out_path, *, exclude_dirs=EXCLUDE_DIRS, scope=None, limits=LIMITS):
    """Copy an untrusted WordPress tar.gz stream into a clean deterministic archive.

    Rejects links and special files, normalises paths, drops wp-config.php/.maintenance and excluded
    directories. Returns stats (themes/plugins found, wp_version)."""
    stats = {"files": 0, "dirs": 0, "bytes": 0, "themes": set(), "plugins": set(), "wp_version": None,
             "skipped": [], "has_wp_includes": False, "has_wp_content": False}
    w = _Writer(out_path)
    seen = set()
    try:
        with tarfile.open(fileobj=stream, mode="r|gz") as tar:
            for count, m in enumerate(tar, 1):
                if count > limits["max_members"]:
                    raise ValidationError("Archive has too many members", code="unsafe_archive")
                path = normalize(m.name, limits["max_path"])
                if m.issym() or m.islnk() or not (m.isreg() or m.isdir()):
                    raise ValidationError(f"Links and special files are not allowed: {path!r}", code="unsafe_archive")
                if path == "":
                    continue
                if path in SKIP_ROOT_FILES or _excluded(path, exclude_dirs):
                    stats["skipped"].append(path)
                    continue
                if not scope_allows(path, m.isdir(), scope):
                    continue
                if path in seen:
                    raise ValidationError(f"Duplicate archive member {path!r}", code="unsafe_archive")
                seen.add(path)
                parts = path.split("/")
                stats["has_wp_includes"] |= path.startswith("wp-includes/")
                stats["has_wp_content"] |= parts[0] == "wp-content"
                if len(parts) >= 3 and parts[0] == "wp-content" and parts[1] in ("themes", "plugins"):
                    stats[parts[1]].add(parts[2])
                if m.isdir():
                    w.add_dir(path)
                    stats["dirs"] += 1
                    continue
                if m.size > limits["max_file_bytes"]:
                    raise ValidationError(f"File too large: {path!r}", code="unsafe_archive")
                stats["files"] += 1
                stats["bytes"] += m.size
                if stats["bytes"] > limits["max_total_bytes"]:
                    raise ValidationError("Archive expands beyond the size limit", code="unsafe_archive")
                src = tar.extractfile(m)
                if path == "wp-includes/version.php":
                    data = src.read()
                    mv = re.search(rb"\$wp_version\s*=\s*'([0-9][0-9A-Za-z.\-]*)'", data)
                    stats["wp_version"] = mv.group(1).decode() if mv else None
                    src = io.BytesIO(data)
                w.add_file(path, src, m.size, m.mtime)
    except tarfile.TarError as e:
        raise ValidationError(f"Not a valid tar.gz archive: {e}", code="unsafe_archive")
    finally:
        w.close()
    stats["themes"] = sorted(stats["themes"])
    stats["plugins"] = sorted(stats["plugins"])
    return stats


def source_tree_files(src):
    """Regular files of a reviewed source directory, skipping dot-paths and node_modules; links refused."""
    src = Path(src)
    out = []
    for p in sorted(src.rglob("*")):
        rel = p.relative_to(src)
        if any(part.startswith(".") or part == "node_modules" for part in rel.parts):
            continue
        if p.is_symlink() or (not p.is_file() and not p.is_dir()):
            raise ValidationError(f"Source contains a link or special file: {p}", code="unsafe_source")
        if p.is_file():
            out.append((rel.as_posix(), p))
    return out


def code_archive(out_path, components):
    """Code-only archive from reviewed project sources.

    components: list of (kind, name, source_dir) with kind in themes|plugins|mu-plugins."""
    w = _Writer(out_path)
    try:
        for kind, name, src in components:
            if kind not in ("themes", "plugins", "mu-plugins"):
                raise ValidationError(f"Unknown component kind {kind}")
            ids.validate_component(name)
            prefix = f"wp-content/{kind}/{name}" if kind != "mu-plugins" else "wp-content/mu-plugins"
            w.add_dir(prefix)
            for rel, p in source_tree_files(src):
                with open(p, "rb") as f:
                    w.add_file(f"{prefix}/{rel}", f, p.stat().st_size)
    finally:
        w.close()


def scan_archive(path, scope=None, limits=LIMITS):
    """Read-only scan with the server's rules. Returns stats."""
    stats = {"files": 0, "bytes": 0, "themes": set(), "plugins": set(), "has_wp_includes": False,
             "has_wp_content": False, "wp_version": None}
    seen = set()
    try:
        with open(path, "rb") as f, tarfile.open(fileobj=f, mode="r|gz") as tar:
            for count, m in enumerate(tar, 1):
                if count > limits["max_members"]:
                    raise ValidationError("Archive has too many members", code="unsafe_archive")
                p = normalize(m.name, limits["max_path"])
                if m.issym() or m.islnk() or not (m.isreg() or m.isdir()):
                    raise ValidationError(f"Links and special files are not allowed: {p!r}", code="unsafe_archive")
                if p == "" or p in SKIP_ROOT_FILES:
                    continue
                if not scope_allows(p, m.isdir(), scope):
                    raise ValidationError(f"Path outside the declared code scope: {p!r}", code="unsafe_archive")
                if p in seen:
                    raise ValidationError(f"Duplicate member {p!r}", code="unsafe_archive")
                seen.add(p)
                parts = p.split("/")
                stats["has_wp_includes"] |= p.startswith("wp-includes/")
                stats["has_wp_content"] |= parts[0] == "wp-content"
                if len(parts) >= 3 and parts[0] == "wp-content" and parts[1] in ("themes", "plugins"):
                    stats[parts[1]].add(parts[2])
                if m.isreg():
                    stats["files"] += 1
                    stats["bytes"] += m.size
                    if m.size > limits["max_file_bytes"] or stats["bytes"] > limits["max_total_bytes"]:
                        raise ValidationError("Archive exceeds size limits", code="unsafe_archive")
    except tarfile.TarError as e:
        raise ValidationError(f"Not a valid tar.gz archive: {e}", code="unsafe_archive")
    stats["themes"] = sorted(stats["themes"])
    stats["plugins"] = sorted(stats["plugins"])
    return stats


def sql_precheck(path, table_prefix):
    """Fast local rejection of statements the server refuses; the server's scanner remains authoritative."""
    found_options = False
    pat = re.compile(rb"CREATE TABLE (?:IF NOT EXISTS )?`" + re.escape(table_prefix.encode()) + rb"options`")
    with open(path, "rb") as f:
        for n, line in enumerate(f, 1):
            if FORBIDDEN_SQL.match(line):
                raise ValidationError(f"database.sql line {n}: statement a receiving host refuses "
                                      f"({line[:60].decode(errors='replace').strip()})", code="unsafe_database")
            if not found_options and pat.search(line[:300]):
                found_options = True
    if not found_options:
        raise ValidationError(f"database.sql does not create {table_prefix}options", code="unsafe_database")


# ---------------------------------------------------------------- manifests

def requirements_doc(reqs, wp_version):
    doc = {"schema_version": SCHEMA_VERSION,
           "php": {"version": reqs["php"], "extensions": sorted(set(reqs.get("php_extensions") or ["mysqli"]))},
           "database": {"engine": "mysql", "version": reqs.get("mysql", ">=8.0"), "charset": "utf8mb4"}}
    if wp_version and wp_version != "0":
        doc["wordpress"] = {"version": wp_version}
    return doc


def package_entries(items, custom, commercial, active=None):
    out = []
    for it in items:
        slug = it.get("name") or it.get("slug")
        if not slug or not ids.COMPONENT_RE.match(slug):
            continue
        e = {"slug": slug}
        v = it.get("version")
        if isinstance(v, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+){0,3}(?:[-+][0-9A-Za-z.-]+)?", v) and len(v) <= 40:
            e["version"] = v
        if "status" in it:
            e["active"] = it["status"] in ("active", "active-network", "parent")
        elif active is not None:
            e["active"] = slug == active
        e["source"] = "custom" if slug in custom else ("commercial" if slug in commercial else "wordpress.org")
        out.append(e)
    return out


def build_manifest(*, slug, classification, mode, files, wordpress, requirements, source_url=None,
                   requested_domain=None, title=None, code_scope=None, contains_personal_data=False,
                   db_upgrade=False, deployment_id=None, staging=None):
    if mode not in MODES:
        raise ValidationError(f"Unknown deployment mode {mode!r}")
    site = {"slug": ids.validate_slug(slug), "classification": classification,
            "requested_domain": ids.validate_domain(requested_domain) if requested_domain else None}
    if title:
        site["title"] = title[:200]
    private = classification == "private-staging"
    security = {"contains_personal_data": bool(contains_personal_data), "search_indexing": not private}
    if private:
        policy = {"block_email": True, "mail_redirect": None, "block_payments": True,
                  "allowed_payment_gateways": ["cod"], "block_external_http": True,
                  "http_allowlist": ["api.wordpress.org", "downloads.wordpress.org"]}
        policy.update(staging or {})
        # Private staging must stay safe: these protections cannot be switched off from a project file.
        for k in ("block_email", "block_payments", "block_external_http"):
            policy[k] = True
        security["staging"] = policy
    m = {"protocol": PROTOCOL, "schema_version": SCHEMA_VERSION,
         "deployment_id": deployment_id or new_deployment_id(slug),
         "created_at": utc_now().strftime("%Y-%m-%dT%H:%M:%SZ"),
         "generator": dict(GENERATOR), "site": site, "deployment_mode": mode,
         "wordpress": wordpress, "requirements": {"php": requirements["php"],
                                                  "database": {"engine": "mysql",
                                                               "version": requirements.get("mysql", ">=8.0")}},
         "files": files, "security": security,
         "post_deploy": {"db_upgrade": bool(db_upgrade), "flush_rewrite_rules": True}}
    if source_url:
        m["source"] = {"url": source_url.rstrip("/")}
    if mode == "code-only":
        m["code_scope"] = code_scope
    return m


def write_bundle(out_dir, *, manifest_fields, archive_path, database_path=None, requirements=None):
    """Assemble a bundle directory from prepared payload files (moved in), then manifest + checksums."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=False)
    out.chmod(0o700)
    os.replace(archive_path, out / "wordpress-files.tar.gz")
    names = ["wordpress-files.tar.gz"]
    if database_path:
        os.replace(database_path, out / "database.sql")
        names.append("database.sql")
    (out / "requirements.json").write_text(json.dumps(requirements, indent=2) + "\n", encoding="utf-8")
    names.append("requirements.json")
    files = {n: {"sha256": sha256_file(out / n), "size": (out / n).stat().st_size} for n in names}
    manifest = build_manifest(files=files, **manifest_fields)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    lines = [f"{sha256_file(out / n)}  {n}" for n in sorted(names + ["manifest.json"])]
    (out / "checksums.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for n in names + ["manifest.json", "checksums.sha256"]:
        (out / n).chmod(0o600)
    return manifest


def validate_bundle(path, *, expected_slug=None, expected_classification=None, scan=True):
    """Validate a bundle the way a receiving host does. Returns (manifest, digest, stats)."""
    path = Path(path)
    if path.is_symlink() or not path.is_dir():
        raise ValidationError(f"{path} is not a bundle directory", code="invalid_bundle")
    entries = {}
    for e in os.scandir(path):
        if not e.is_file(follow_symlinks=False):
            raise ValidationError(f"Bundle entry {e.name!r} is not a regular file", code="invalid_bundle")
        entries[e.name] = e.stat(follow_symlinks=False).st_size
    try:
        m = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ValidationError(f"manifest.json unreadable: {e}", code="invalid_manifest")
    if not isinstance(m, dict) or m.get("protocol") != PROTOCOL or m.get("schema_version") != SCHEMA_VERSION:
        raise ValidationError("Not a whm-deployment 1.0 manifest", code="unsupported_protocol")
    errors = jsonschema_lite.validate_named(m, "manifest.schema.json")
    if errors:
        raise ValidationError("Manifest does not match the bundle schema", code="invalid_manifest",
                              details={"errors": errors[:20]})
    ids.validate_slug(m["site"]["slug"])
    if expected_slug and m["site"]["slug"] != expected_slug:
        raise ValidationError(f"Bundle is for {m['site']['slug']!r}, not {expected_slug!r}", code="slug_mismatch")
    if expected_classification and m["site"]["classification"] != expected_classification:
        raise ValidationError(f"Bundle classification {m['site']['classification']!r} does not match the project "
                              f"({expected_classification!r})", code="classification_mismatch")
    expected = set(m["files"]) | {"manifest.json", "checksums.sha256"}
    if m["deployment_mode"] == "code-only" and "database.sql" in entries:
        raise ValidationError("Code-only bundles must not contain database.sql", code="invalid_bundle")
    if set(entries) != expected:
        raise ValidationError("Bundle files do not match the manifest", code="invalid_bundle",
                              details={"unexpected": sorted(set(entries) - expected),
                                       "missing": sorted(expected - set(entries))})
    sums = {}
    for line in (path / "checksums.sha256").read_text(encoding="utf-8").splitlines():
        if line.strip():
            mm = re.fullmatch(r"([0-9a-f]{64}) [ *]([A-Za-z0-9._-]+)", line.strip())
            if not mm:
                raise ValidationError("checksums.sha256 is malformed", code="invalid_checksums")
            sums[mm.group(2)] = mm.group(1)
    if set(sums) != expected - {"checksums.sha256"}:
        raise ValidationError("checksums.sha256 must list exactly the manifest and payload files",
                              code="invalid_checksums")
    for n, s in sums.items():
        actual = sha256_file(path / n)
        if actual != s or (n in m["files"] and (m["files"][n]["sha256"] != actual or m["files"][n]["size"] != entries[n])):
            raise ValidationError(f"Checksum mismatch for {n}", code="checksum_mismatch")
    req = json.loads((path / "requirements.json").read_text(encoding="utf-8"))
    errors = jsonschema_lite.validate_named(req, "requirements.schema.json")
    if errors:
        raise ValidationError("requirements.json does not match the schema", code="invalid_requirements",
                              details={"errors": errors[:20]})
    if req["php"]["version"].replace(" ", "") != m["requirements"]["php"].replace(" ", ""):
        raise ValidationError("requirements.json PHP constraint differs from the manifest", code="invalid_requirements")
    stats = None
    if scan:
        scope = m.get("code_scope") if m["deployment_mode"] == "code-only" else None
        stats = scan_archive(path / "wordpress-files.tar.gz", scope)
        if m["deployment_mode"] == "code-only":
            missing = (set(scope["themes"]) | set(scope["plugins"])) - (set(stats["themes"]) | set(stats["plugins"]))
            if missing:
                raise ValidationError("Code scope lists components missing from the archive: " + ", ".join(sorted(missing)),
                                      code="incomplete_bundle")
        else:
            if not (stats["has_wp_includes"] and stats["has_wp_content"]):
                raise ValidationError("Full bundles need a complete WordPress tree", code="incomplete_bundle")
            sql_precheck(path / "database.sql", m["wordpress"]["table_prefix"])
    return m, sha256_file(path / "manifest.json"), stats


# ---------------------------------------------------------------- responses

RESPONSE_STATUSES = ("success", "failed", "rolled_back", "rejected", "pending_approval", "error")


def parse_response(text):
    """Parse one gateway JSON response. Anything unparseable is an error, never success."""
    text = (text or "").strip()
    data = None
    for candidate in (text, text.splitlines()[-1] if text else ""):
        try:
            data = json.loads(candidate)
            break
        except (json.JSONDecodeError, IndexError):
            continue
    if not isinstance(data, dict):
        return {"status": "error", "protocol_version": SCHEMA_VERSION,
                "error": {"code": "bad_response", "message": text[-300:] or "empty response"}}
    errors = jsonschema_lite.validate_named(data, "response.schema.json")
    if errors:
        return {"status": "error", "protocol_version": SCHEMA_VERSION,
                "error": {"code": "invalid_response", "message": "; ".join(errors[:5])}, "raw": data}
    return data


def deployed(response):
    """A client must treat anything but status=success as not deployed (protocol §8)."""
    return isinstance(response, dict) and response.get("status") == "success"
