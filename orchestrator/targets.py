"""Named migration targets: client hosting, reached with SSH + WP-CLI or handled manually.

Each target lives in a Git-ignored dotenv file, `.env.migrate.<target>` (see .env.migrate.example).
Only *paths* to credentials are stored. Values that look like private keys or passwords are refused.
"""
import os
import re
from pathlib import Path

from . import ids
from .errors import NotFoundError, ValidationError

MIGRATE_KEYS = {"MIGRATE_METHOD", "MIGRATE_HOSTING_TYPE", "MIGRATE_HOST", "MIGRATE_PORT", "MIGRATE_USER",
                "MIGRATE_SSH_KEY", "MIGRATE_KNOWN_HOSTS", "MIGRATE_WP_PATH", "MIGRATE_URL", "MIGRATE_WP_CLI",
                "MIGRATE_PHP_VERSION", "MIGRATE_ALLOW_UNENCRYPTED_KEY", "MIGRATE_BACKUP_DIR",
                "MIGRATE_WEB_ROOT"}
MIGRATION_METHODS = ("ssh-wpcli", "portable-package", "provider-tool", "migration-plugin", "manual")
HOSTING_TYPES = ("vps", "cpanel", "managed", "shared", "admin-only", "unknown")
SECRET_HINT = re.compile(r"(PASSWORD|PASSPHRASE|SECRET|TOKEN|PRIVATE_KEY)", re.I)
HOST_RE = re.compile(r"^(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$|^[0-9a-fA-F:.]{2,45}$")
USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
WP_PATH_RE = re.compile(r"^/[A-Za-z0-9._/-]{1,200}$")
PHP_VERSION_RE = re.compile(r"^[5-9]\.[0-9]{1,2}$")


def parse_env(path, allowed):
    path = Path(path)
    if path.is_symlink():
        raise ValidationError(f"{path.name} must not be a symlink")
    values = {}
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        key, sep, value = s.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if not sep or not re.fullmatch(r"[A-Z][A-Z0-9_]*", key):
            raise ValidationError(f"{path.name} line {n}: expected KEY=value")
        if "BEGIN" in value and "PRIVATE KEY" in value or value.startswith("-----"):
            raise ValidationError(f"{path.name} line {n}: private key material must never be stored in env files; "
                                  "store the path to the key file instead", code="secret_in_config")
        if key not in allowed:
            hint = " (secrets are not accepted: use an SSH key path)" if SECRET_HINT.search(key) else ""
            raise ValidationError(f"{path.name} line {n}: unknown key {key}{hint}", code="unknown_config_key")
        values[key] = value
    return values


def _expand(p):
    return Path(os.path.expanduser(p)) if p else None


def _check_host(host, what):
    if not host or not HOST_RE.match(host) or host.startswith("-"):
        raise ValidationError(f"{what}: invalid host {host!r}")
    return host


def _check_user(user, what):
    if not user or not USER_RE.match(user):
        raise ValidationError(f"{what}: invalid SSH user {user!r}")
    return user


def _check_port(port, what):
    try:
        p = int(port or 22)
    except ValueError:
        raise ValidationError(f"{what}: invalid port {port!r}")
    if not 1 <= p <= 65535:
        raise ValidationError(f"{what}: invalid port {port!r}")
    return p


class SshEndpoint:
    def __init__(self, name, host, port, user, key, known_hosts, allow_unencrypted_key=False):
        self.name, self.host, self.port, self.user = name, host, port, user
        self.key, self.known_hosts, self.allow_unencrypted_key = key, known_hosts, allow_unencrypted_key

    def public(self):
        return {"target": self.name, "host": self.host, "port": self.port, "user": self.user,
                "ssh_key": str(self.key), "known_hosts": str(self.known_hosts)}


class MigrationTarget(SshEndpoint):
    def __init__(self, name, method, hosting_type, wp_path, url, wp_cli, php_version, **kw):
        super().__init__(name, **kw)
        self.method, self.hosting_type, self.wp_path = method, hosting_type, wp_path
        self.url, self.wp_cli, self.php_version = url, wp_cli, php_version
        self.backup_dir = None   # absolute; None = <SSH user's home>/wpctl-backups, resolved on the destination
        self.web_root = None     # absolute document root when WordPress lives in a subfolder of it

    @property
    def uses_ssh(self):
        return self.method == "ssh-wpcli"

    def public(self):
        d = {"target": self.name, "method": self.method, "hosting_type": self.hosting_type, "url": self.url,
             "php_version": self.php_version}
        if self.uses_ssh:
            d.update(super().public())
            d["wp_path"] = self.wp_path
            d["backup_dir"] = self.backup_dir or "~/wpctl-backups"
        return d


def load_migration_target(root, name):
    name = ids.validate_target(name)
    path = Path(root) / f".env.migrate.{name}"
    if not path.is_file():
        raise NotFoundError(f"Migration target {name!r} is not configured (.env.migrate.{name}; "
                            "see .env.migrate.example)", code="no_target")
    v = parse_env(path, MIGRATE_KEYS)
    what = f"migration target {name}"
    method = v.get("MIGRATE_METHOD", "manual")
    if method not in MIGRATION_METHODS:
        raise ValidationError(f"{what}: MIGRATE_METHOD must be one of {', '.join(MIGRATION_METHODS)}")
    hosting = v.get("MIGRATE_HOSTING_TYPE", "unknown")
    if hosting not in HOSTING_TYPES:
        raise ValidationError(f"{what}: MIGRATE_HOSTING_TYPE must be one of {', '.join(HOSTING_TYPES)}")
    url = v.get("MIGRATE_URL") or None
    if url and not re.fullmatch(r"https?://[a-z0-9.-]+(?::[0-9]{1,5})?/?", url):
        raise ValidationError(f"{what}: MIGRATE_URL must be an origin such as https://client.example")
    php = v.get("MIGRATE_PHP_VERSION") or None
    if php and not PHP_VERSION_RE.match(php):
        raise ValidationError(f"{what}: MIGRATE_PHP_VERSION must look like 8.2")
    kw = dict(host=None, port=22, user=None, key=None, known_hosts=None)
    wp_path = wp_cli = backup_dir = web_root = None
    if method == "ssh-wpcli":
        wp_path = v.get("MIGRATE_WP_PATH", "")
        if not WP_PATH_RE.match(wp_path) or ".." in wp_path.split("/"):
            raise ValidationError(f"{what}: MIGRATE_WP_PATH must be an absolute path without '..'")
        wp_cli = v.get("MIGRATE_WP_CLI", "wp")
        if not re.fullmatch(r"wp|/[A-Za-z0-9._/-]{1,200}", wp_cli):
            raise ValidationError(f"{what}: MIGRATE_WP_CLI must be 'wp' or an absolute path")
        for var in ("MIGRATE_BACKUP_DIR", "MIGRATE_WEB_ROOT"):
            val = v.get(var) or None
            if val and (not WP_PATH_RE.match(val) or ".." in val.split("/")):
                raise ValidationError(f"{what}: {var} must be an absolute path without '..'")
        backup_dir, web_root = (v.get("MIGRATE_BACKUP_DIR") or None), (v.get("MIGRATE_WEB_ROOT") or None)
        if backup_dir:
            backup_dir = backup_dir.rstrip("/")
        key = _expand(v.get("MIGRATE_SSH_KEY"))
        if not key:
            raise ValidationError(f"{what}: MIGRATE_SSH_KEY (path) is required for ssh-wpcli")
        kw = dict(host=_check_host(v.get("MIGRATE_HOST"), what), port=_check_port(v.get("MIGRATE_PORT"), what),
                  user=_check_user(v.get("MIGRATE_USER"), what), key=key,
                  known_hosts=_expand(v.get("MIGRATE_KNOWN_HOSTS") or f"~/.ssh/known_hosts_{name}"),
                  allow_unencrypted_key=v.get("MIGRATE_ALLOW_UNENCRYPTED_KEY", "").lower() == "true")
    t = MigrationTarget(name, method, hosting, wp_path, url and url.rstrip("/"), wp_cli, php, **kw)
    t.backup_dir, t.web_root = backup_dir, web_root
    return t
