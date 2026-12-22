"""Git-ignored local state under state/: locks, claims, test records and deployment history.

* Lock: an exclusive flock held for the duration of one mutating wpctl command (per site, plus one for
  the shared runtime). A second command on the same site fails fast instead of interleaving.
* Claim: a longer-lived marker saying which coordinator (claude, codex, a person) currently owns a
  site. Mutating commands refuse when another owner holds the claim. Set WPCTL_OWNER in each client.
* Test record: what `wpctl test` verified, with a fingerprint of the project sources, so deploy can
  detect changes made after testing.
"""
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import socket
from pathlib import Path

from .errors import ConflictError

SOURCE_SKIP_DIRS = {"node_modules", "playwright-report", "test-results", ".git", "__pycache__"}
# Planning records do not change what is deployed.
SOURCE_SKIP_FILES = {"brief.md", "plan.md", "content.md", "design.md", "review.md", "handoff.md"}


def state_dir(root, *parts):
    d = Path(root) / "state"
    d.mkdir(exist_ok=True)
    d.chmod(0o700)
    for p in parts:
        d = d / p
        d.mkdir(exist_ok=True)
    return d


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@contextlib.contextmanager
def lock(root, name, *, wait=False):
    path = state_dir(root, "locks") / f"{name}.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
    except BlockingIOError:
        os.close(fd)
        holder = Path(path).read_text(errors="replace").strip() or "another wpctl process"
        raise ConflictError(f"{name} is busy ({holder}); wait for it to finish. Concurrent changes to one site or "
                            "the shared runtime are refused.", code="locked")
    try:
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"pid {os.getpid()} on {socket.gethostname()} since {now()}\n".encode(), 0)
        yield
    finally:
        try:
            os.ftruncate(fd, 0)
        except OSError:
            pass
        os.close(fd)


def owner_from_env(env=None):
    env = os.environ if env is None else env
    owner = env.get("WPCTL_OWNER", "").strip()
    return owner if owner and all(c.isalnum() or c in "-_." for c in owner) and len(owner) <= 40 else None


def claim_path(root, slug):
    return state_dir(root, "claims") / f"{slug}.json"


def read_claim(root, slug):
    p = claim_path(root, slug)
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text())
    except json.JSONDecodeError:
        return {"owner": "unknown (corrupt claim file)"}


def set_claim(root, slug, owner, note=""):
    existing = read_claim(root, slug)
    if existing and existing.get("owner") != owner:
        raise ConflictError(f"{slug} is claimed by {existing.get('owner')} since {existing.get('since')}; release it "
                            f"first (wpctl release {slug} --owner {existing.get('owner')})", code="claimed")
    data = {"owner": owner, "since": (existing or {}).get("since") or now(), "note": note[:200]}
    claim_path(root, slug).write_text(json.dumps(data) + "\n")
    return data


def release_claim(root, slug, owner):
    existing = read_claim(root, slug)
    if not existing:
        return False
    if existing.get("owner") != owner:
        raise ConflictError(f"{slug} is claimed by {existing.get('owner')}, not {owner}", code="claimed")
    claim_path(root, slug).unlink()
    return True


def check_claim(root, slug, env=None):
    """Refuse a mutating command when another coordinator owns the site."""
    existing = read_claim(root, slug)
    if not existing:
        return None
    me = owner_from_env(env)
    if me != existing.get("owner"):
        raise ConflictError(f"{slug} is claimed by {existing.get('owner')!r} (since {existing.get('since')}); you are "
                            f"{me or 'unidentified (set WPCTL_OWNER)'}. Hand off via handoff.md, then release the claim.",
                            code="claimed")
    return existing


def source_fingerprint(folder):
    """SHA-256 over every deployable file in a project folder (paths + contents)."""
    folder = Path(folder)
    h = hashlib.sha256()
    for p in sorted(folder.rglob("*")):
        rel = p.relative_to(folder)
        if any(part in SOURCE_SKIP_DIRS or part.startswith(".") for part in rel.parts):
            continue
        if len(rel.parts) == 1 and rel.name in SOURCE_SKIP_FILES:
            continue
        if p.is_file() and not p.is_symlink():
            h.update(rel.as_posix().encode() + b"\0")
            with open(p, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            h.update(b"\0")
    return h.hexdigest()


def write_test_record(root, slug, record):
    p = state_dir(root, "tests") / f"{slug}.json"
    p.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    p.chmod(0o600)
    return p


def read_test_record(root, slug):
    p = Path(root) / "state" / "tests" / f"{slug}.json"
    return json.loads(p.read_text()) if p.is_file() else None


def append_history(root, slug, entry):
    p = state_dir(root, "deployments") / f"{slug}.jsonl"
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")
    p.chmod(0o600)


def read_history(root, slug):
    p = Path(root) / "state" / "deployments" / f"{slug}.jsonl"
    if not p.is_file():
        return []
    out = []
    for line in p.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out
