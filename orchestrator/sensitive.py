"""Detect confidential material that is tracked (or about to be) by the parent repository.

Reports only. It never rewrites Git history or deletes files: remediation is a human decision
(docs/projects.md "If something sensitive was committed").
"""
import re
import subprocess
from pathlib import Path

RULES = [
    (re.compile(r"^clients/"), "private client project"),
    (re.compile(r"^(private|bundles|backups|state|generated|commercial-assets)/"), "runtime or confidential directory"),
    (re.compile(r"(^|/)\.env(\.(?!example$)[^/]+)?$"), "environment file (may contain secrets)"),
    (re.compile(r"\.(sql|sql\.gz|sql\.zip)$", re.I), "database dump"),
    (re.compile(r"(^|/)(id_rsa|id_ed25519|id_ecdsa|id_dsa)(\.pub)?$"), "SSH key"),
    (re.compile(r"\.(pem|key|p12|pfx|ppk)$", re.I), "private key or certificate bundle"),
    (re.compile(r"(^|/)known_hosts", re.I), "SSH host keys of a real server"),
    (re.compile(r"(^|/)wp-config\.php$"), "WordPress configuration with credentials"),
    (re.compile(r"(^|/)(license|licence)[-_]?(key|code)s?(\.[a-z]+)?$", re.I), "licence key file"),
    (re.compile(r"\.(zip|tar\.gz|tgz|rar|7z)$", re.I), "archive (commercial package or bundle?)"),
    (re.compile(r"(^|/)(playwright-report|test-results)/"), "test output (screenshots/traces)"),
]
CONTENT_RULES = [
    (re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----"), "private key material"),
    (re.compile(rb"(?i)\b(?:DB_PASSWORD|MYSQL_ROOT_PASSWORD)['\"]?\s*[=,]\s*['\"]?[A-Za-z0-9]{12,}"), "database password"),
    (re.compile(rb"\bAKIA[0-9A-Z]{16}\b"), "AWS access key id"),
    (re.compile(rb"\bgh[pousr]_[A-Za-z0-9]{36,}\b"), "GitHub token"),
    (re.compile(rb"\bsk_live_[A-Za-z0-9]{16,}\b"), "Stripe live secret key"),
]
ALLOW = {".env.example", ".env.migrate.example"}
ALLOW_PREFIXES = ("tests/fixtures/",)


def check_paths(paths):
    findings = []
    for p in paths:
        if Path(p).name in ALLOW or p.startswith(ALLOW_PREFIXES):
            continue
        for rx, why in RULES:
            if rx.search(p):
                findings.append({"path": p, "reason": why})
                break
    return findings


def check_contents(root, paths, max_bytes=2_000_000):
    findings = []
    for p in paths:
        f = Path(root) / p
        if p.startswith(ALLOW_PREFIXES) or not f.is_file() or f.is_symlink() or f.stat().st_size > max_bytes:
            continue
        data = f.read_bytes()
        for rx, why in CONTENT_RULES:
            if rx.search(data):
                findings.append({"path": p, "reason": why})
                break
    return findings


def tracked_files(root):
    r = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True)
    return [x for x in r.stdout.decode().split("\0") if x]


def staged_files(root):
    r = subprocess.run(["git", "-C", str(root), "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR"],
                       capture_output=True, check=True)
    return [x for x in r.stdout.decode().split("\0") if x]


def audit(root, staged=False):
    paths = staged_files(root) if staged else tracked_files(root)
    return check_paths(paths) + check_contents(root, paths)
