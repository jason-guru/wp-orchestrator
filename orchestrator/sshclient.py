"""Hardened SSH invocation and operator authorization.

Used by the migration toolkit to reach client hosting. Security properties (tested in tests/test_sshclient.py):
* argv lists only, never a shell; every value is validated before use;
* the user's ~/.ssh/config is ignored (-F none) so no ProxyCommand/LocalCommand can be injected;
* strict host-key checking against a dedicated known_hosts file that must already pin the host;
* no agent, no forwarding, no password/keyboard-interactive authentication;
* the SSH agent is never consulted (IdentityAgent=none): an encrypted key asks for its passphrase on
  the operator's terminal, which an AI coding agent cannot answer.

Operator authorization reads a typed confirmation from /dev/tty, not stdin, and refuses when no
terminal is attached. Neither is a sandbox on its own: keep the SSH key passphrase-protected
and out of any agent-reachable ssh-agent (docs/migration.md "Authorization").
"""
import base64
import os
import re
import shlex
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from .errors import AuthorizationError, InfrastructureError, ValidationError

# Environment markers set by coding agents. Detection is defence in depth, never the only control.
AGENT_ENV_MARKERS = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CODEX_SANDBOX", "CODEX_SANDBOX_NETWORK_DISABLED",
                     "CODEX_THREAD_ID", "CODEX_CI")


def ssh_options(endpoint, control_path=None):
    opts = ["-F", "none",
            "-o", "BatchMode=no",
            "-o", "StrictHostKeyChecking=yes",
            "-o", f"UserKnownHostsFile={endpoint.known_hosts}",
            "-o", "GlobalKnownHostsFile=/dev/null",
            "-o", "UpdateHostKeys=no",
            "-o", "CheckHostIP=no",
            "-o", "IdentitiesOnly=yes",
            "-o", f"IdentityFile={endpoint.key}",
            "-o", "IdentityAgent=none",
            "-o", "PubkeyAuthentication=yes",
            "-o", "PasswordAuthentication=no",
            "-o", "KbdInteractiveAuthentication=no",
            "-o", "ForwardAgent=no",
            "-o", "ForwardX11=no",
            "-o", "ClearAllForwardings=yes",
            "-o", "PermitLocalCommand=no",
            "-o", "ConnectTimeout=20",
            "-o", "ServerAliveInterval=30",
            "-p", str(int(endpoint.port))]
    if control_path:
        opts += ["-o", f"ControlPath={control_path}"]
    else:
        opts += ["-o", "ControlMaster=no", "-o", "ControlPath=none"]
    return opts


def destination(endpoint):
    for part in (endpoint.user, endpoint.host):
        if not part or part.startswith("-") or any(c in part for c in "@ \t\n'\"`$;&|<>\\"):
            raise ValidationError("Unsafe SSH destination")
    return f"{endpoint.user}@{endpoint.host}"


def build_argv(endpoint, remote_command, control_path=None):
    if not isinstance(remote_command, str) or "\n" in remote_command or "\0" in remote_command:
        raise ValidationError("Unsafe remote command")
    return ["ssh", *ssh_options(endpoint, control_path), "-T", destination(endpoint), "--", remote_command]


def key_is_encrypted(path):
    """True/False for OpenSSH or PEM private keys; None when the format is not recognised."""
    try:
        text = Path(path).read_text(encoding="ascii", errors="replace")
    except OSError as e:
        raise ValidationError(f"Cannot read SSH key {path}: {e.strerror}")
    if "BEGIN OPENSSH PRIVATE KEY" in text:
        body = "".join(l for l in text.splitlines() if l and not l.startswith("-----"))
        try:
            raw = base64.b64decode(body)
        except ValueError:
            return None
        magic = b"openssh-key-v1\0"
        if not raw.startswith(magic):
            return None
        (n,) = struct.unpack(">I", raw[len(magic):len(magic) + 4])
        cipher = raw[len(magic) + 4:len(magic) + 4 + n]
        return cipher != b"none"
    if "BEGIN ENCRYPTED PRIVATE KEY" in text or "Proc-Type: 4,ENCRYPTED" in text:
        return True
    if re.search(r"BEGIN (RSA|EC|DSA)? ?PRIVATE KEY", text):
        return False
    return None


def preflight(endpoint, *, runner=subprocess.run):
    """Check key file, key protection and the pinned host key before any connection."""
    key = Path(endpoint.key)
    if not key.is_file():
        raise ValidationError(f"SSH key not found: {key}", code="ssh_key_missing")
    if key.stat().st_mode & 0o077:
        raise ValidationError(f"SSH key {key} must not be readable by group/others (chmod 600)", code="ssh_key_mode")
    enc = key_is_encrypted(key)
    if enc is False and not endpoint.allow_unencrypted_key:
        raise AuthorizationError(
            f"SSH key {key} has no passphrase. Deployment keys must be passphrase-protected so only the operator can "
            "use them (set *_ALLOW_UNENCRYPTED_KEY=true only for an isolated test target).", code="ssh_key_unprotected")
    kh = Path(endpoint.known_hosts)
    if not kh.is_file():
        raise ValidationError(
            f"Pinned known_hosts file {kh} is missing. Pin the server key first and compare its fingerprint "
            "out-of-band (docs/migration.md).", code="host_key_not_pinned")
    lookup = endpoint.host if int(endpoint.port) == 22 else f"[{endpoint.host}]:{int(endpoint.port)}"
    r = runner(["ssh-keygen", "-F", lookup, "-f", str(kh)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if r.returncode != 0:
        raise ValidationError(f"{kh} has no host key for {lookup}; refusing to trust on first use",
                              code="host_key_not_pinned")
    return {"key_encrypted": enc}


def agent_environment(env=None):
    env = os.environ if env is None else env
    return sorted(k for k in AGENT_ENV_MARKERS if env.get(k))


def operator_confirm(prompt, expected, *, tty_path="/dev/tty", env=None):
    """Require the human to type `expected` on the controlling terminal."""
    markers = agent_environment(env)
    if markers:
        raise AuthorizationError(
            "This operation needs the human operator and was started from an AI coding agent session "
            f"({', '.join(markers)}). Run it yourself in a separate terminal.", code="operator_required")
    try:
        fd = os.open(tty_path, os.O_RDWR | os.O_NOCTTY)
    except OSError:
        raise AuthorizationError("No interactive terminal: operator confirmation is required", code="operator_required")
    with os.fdopen(fd, "r+", buffering=1) as tty:
        tty.write(f"\n{prompt}\nType '{expected}' to continue: ")
        tty.flush()
        answer = tty.readline().strip()
    if answer != expected:
        raise AuthorizationError("Operator confirmation did not match; nothing was changed", code="not_confirmed")
    return True


class Session:
    """One authenticated SSH master connection for a sequence of commands (one passphrase prompt)."""

    def __init__(self, endpoint, *, runner=subprocess.run):
        self.endpoint = endpoint
        self.runner = runner
        self.tmp = None
        self.control = None

    def __enter__(self):
        self.tmp = tempfile.mkdtemp(prefix="wpctl-ssh-")
        os.chmod(self.tmp, 0o700)
        self.control = os.path.join(self.tmp, "c")
        argv = ["ssh", *ssh_options(self.endpoint, self.control), "-o", "ControlMaster=yes", "-o", "ControlPersist=120",
                "-N", "-f", destination(self.endpoint)]
        r = self.runner(argv)
        if r.returncode != 0:
            self._cleanup()
            raise InfrastructureError(f"SSH connection to {self.endpoint.host} failed (exit {r.returncode})",
                                      code="ssh_failed")
        return self

    def run(self, remote_command, *, stdin=None, capture=True):
        argv = build_argv(self.endpoint, remote_command, self.control)
        return self.runner(argv, stdin=stdin, stdout=subprocess.PIPE if capture else None,
                           stderr=subprocess.PIPE if capture else None)

    def _cleanup(self):
        if self.tmp:
            for name in os.listdir(self.tmp):
                try:
                    os.unlink(os.path.join(self.tmp, name))
                except OSError:
                    pass
            try:
                os.rmdir(self.tmp)
            except OSError:
                pass

    def __exit__(self, *exc):
        try:
            self.runner(["ssh", *ssh_options(self.endpoint, self.control), "-O", "exit", destination(self.endpoint)],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        finally:
            self._cleanup()
        return False


def quote_remote(argv):
    """For client-hosting SSH (not the gateway): join a fixed, validated argv for the remote POSIX shell."""
    return " ".join(shlex.quote(str(a)) for a in argv)


def eprint(*a):
    print(*a, file=sys.stderr, flush=True)
