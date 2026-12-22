"""Website identifiers, compatible with the bundle format (docs/bundle-format.md).

Every resource name (directories, databases, Docker paths, manifests) is derived from a slug that
passed validate_slug(). Nothing here knows about any particular website.
"""
import re

from .errors import ValidationError

# 3-24 chars, single hyphens, letter first: valid as a DNS label, database name prefix and Linux user.
SLUG_RE = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
SLUG_MIN, SLUG_MAX = 3, 24
HOSTING_RESERVED = frozenset("""
    www www1 www2 mail smtp imap pop pop3 ftp sftp ssh ns ns1 ns2 ns3 dns mx webmail autodiscover
    autoconfig cpanel whm admin administrator root sudo system api app apps cdn static assets media
    status health monitor metrics default localhost local host hosting mysql mariadb db database
    nginx php fpm docker compose redis backup backups incoming deploy wp-deploy wp-host wordpress
    test staging production prod dev development internal private public secure ssl tls acme
    certbot cloudflare git support help billing login logout register dashboard portal
""".split())
# Names that would collide with this repository's own folders, Docker services or stacks.
LOCAL_RESERVED = frozenset("""
    projects clients bundles generated state config docker scripts schemas migration adapters tests
    docs commercial-assets nginx-default bootstrap playwright node-modules shared runtime
""".split())
RESERVED_PREFIXES = ("whm-", "wp-host", "xn-")
# v0.2 accepted these; existing local sites keep working for local-only commands.
LEGACY_SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{0,23}$")

DOMAIN_RE = re.compile(r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$")
TARGET_RE = re.compile(r"^[a-z][a-z0-9-]{1,31}$")
COMPONENT_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
DEPLOYMENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{7,63}$")
APPROVAL_ID_RE = re.compile(r"^apr-[0-9a-f]{32}$")
BACKUP_ID_RE = re.compile(r"^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{6}$")


def validate_slug(slug):
    """Strict rule for every new website and for anything that leaves this machine."""
    if not isinstance(slug, str) or not (SLUG_MIN <= len(slug) <= SLUG_MAX) or not SLUG_RE.match(slug):
        raise ValidationError(
            f"Invalid site slug {slug!r}: use {SLUG_MIN}-{SLUG_MAX} lower-case letters, digits and single hyphens, "
            "starting with a letter and not ending with a hyphen", code="invalid_slug")
    if slug in HOSTING_RESERVED or slug in LOCAL_RESERVED or slug.startswith(RESERVED_PREFIXES):
        raise ValidationError(f"Site slug {slug!r} is reserved", code="reserved_slug")
    return slug


def validate_existing_slug(slug):
    """Lenient rule for local commands on sites created by v0.2 (still path-safe)."""
    if not isinstance(slug, str) or not LEGACY_SLUG_RE.match(slug):
        raise ValidationError(f"Invalid site slug {slug!r}", code="invalid_slug")
    return slug


def validate_domain(domain):
    if not isinstance(domain, str) or not DOMAIN_RE.match(domain):
        raise ValidationError(f"Invalid domain {domain!r}: use a lower-case DNS hostname without scheme, port or path",
                              code="invalid_domain")
    return domain


def validate_target(name):
    if not isinstance(name, str) or not TARGET_RE.match(name):
        raise ValidationError(f"Invalid target name {name!r} (2-32 lower-case letters, digits, hyphens)",
                              code="invalid_target")
    return name


def validate_component(name):
    if not isinstance(name, str) or not COMPONENT_RE.match(name):
        raise ValidationError(f"Invalid theme/plugin directory name {name!r}", code="invalid_component")
    return name


def validate_approval_id(value):
    if not isinstance(value, str) or not APPROVAL_ID_RE.match(value):
        raise ValidationError("Invalid approval id (expected apr-<32 hex>, issued by the server operator)",
                              code="invalid_approval_id")
    return value


def validate_deployment_id(value):
    if not isinstance(value, str) or not DEPLOYMENT_ID_RE.match(value):
        raise ValidationError("Invalid deployment id", code="invalid_deployment_id")
    return value


def validate_backup_id(value):
    if not isinstance(value, str) or not BACKUP_ID_RE.match(value):
        raise ValidationError("Invalid backup id (expected YYYYMMDDTHHMMSSZ-xxxxxx)", code="invalid_backup_id")
    return value


def generate_domain(slug, base_domain):
    """`<site-slug>.<configured-base-domain>`; the base domain always comes from configuration."""
    return validate_domain(f"{validate_slug(slug)}.{validate_domain(base_domain)}")


def db_name(slug):
    return "wp_" + validate_existing_slug(slug).replace("-", "_")
