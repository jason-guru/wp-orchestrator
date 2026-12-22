"""Hardened SSH argument construction, key and host-key preflight, and operator authorization."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from orchestrator import sshclient, targets
from orchestrator.errors import AuthorizationError, ValidationError


def endpoint(**kw):
    d = dict(host="203.0.113.10", port=22, user="deploy", key=Path("/keys/client"),
             known_hosts=Path("/keys/known_hosts_client-a"))
    d.update(kw)
    return targets.SshEndpoint("client-a", **d)


class SshArgumentTests(unittest.TestCase):
    def test_hardened_options(self):
        argv = sshclient.build_argv(endpoint(), "wp core version")
        self.assertEqual(argv[0], "ssh")
        joined = " ".join(argv)
        for opt in ["-F none", "StrictHostKeyChecking=yes", "UserKnownHostsFile=/keys/known_hosts_client-a",
                    "IdentitiesOnly=yes", "IdentityAgent=none", "PasswordAuthentication=no", "ForwardAgent=no",
                    "ClearAllForwardings=yes", "PermitLocalCommand=no", "UpdateHostKeys=no", "ControlPath=none"]:
            self.assertIn(opt, joined)
        self.assertNotIn("StrictHostKeyChecking=no", joined)
        self.assertNotIn("accept-new", joined)
        self.assertEqual(argv[-3:], ["deploy@203.0.113.10", "--", "wp core version"])

    def test_destination_injection_refused(self):
        for kw in [{"host": "-oProxyCommand=x"}, {"user": "a@b"}, {"host": "h;id"}, {"user": "-l"}]:
            with self.assertRaises(ValidationError, msg=kw):
                sshclient.build_argv(endpoint(**kw), "wp core version")

    def test_multiline_remote_command_refused(self):
        with self.assertRaises(ValidationError):
            sshclient.build_argv(endpoint(), "wp option get home\nid")

    def test_remote_quoting_for_client_hosting(self):
        self.assertEqual(sshclient.quote_remote(["wp", "--path=/var/www/a b", "option", "get", "home; rm -rf /"]),
                         "wp '--path=/var/www/a b' option get 'home; rm -rf /'")


@unittest.skipUnless(shutil.which("ssh-keygen"), "ssh-keygen not available")
class KeyAndHostKeyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def keygen(self, name, passphrase):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", passphrase, "-f", str(self.d / name)], check=True)
        return self.d / name

    def test_encryption_detection(self):
        self.assertTrue(sshclient.key_is_encrypted(self.keygen("enc", "correct horse battery")))
        self.assertFalse(sshclient.key_is_encrypted(self.keygen("plain", "")))

    def test_preflight(self):
        key = self.keygen("enc", "correct horse battery")
        kh = self.d / "known_hosts"
        ep = endpoint(key=key, known_hosts=kh)
        with self.assertRaises(ValidationError):  # host key not pinned
            sshclient.preflight(ep)
        pub = (self.d / "enc.pub").read_text().split()
        kh.write_text(f"203.0.113.10 {pub[0]} {pub[1]}\n")
        self.assertEqual(sshclient.preflight(ep), {"key_encrypted": True})
        with self.assertRaises(ValidationError):  # pinned for port 22 only
            sshclient.preflight(endpoint(key=key, known_hosts=kh, port=2222))
        plain = self.keygen("plain", "")
        with self.assertRaises(AuthorizationError):
            sshclient.preflight(endpoint(key=plain, known_hosts=kh))
        self.assertEqual(sshclient.preflight(endpoint(key=plain, known_hosts=kh, allow_unencrypted_key=True)),
                         {"key_encrypted": False})
        os.chmod(key, 0o644)
        with self.assertRaises(ValidationError):
            sshclient.preflight(ep)


class OperatorAuthorizationTests(unittest.TestCase):
    def test_agent_sessions_refused(self):
        for marker in ["CLAUDECODE", "CODEX_SANDBOX"]:
            with self.assertRaises(AuthorizationError):
                sshclient.operator_confirm("x", "lumen-cafe", env={marker: "1"})

    def test_no_terminal_refused(self):
        with self.assertRaises(AuthorizationError):
            sshclient.operator_confirm("x", "lumen-cafe", tty_path="/nonexistent/tty", env={})

    def test_wrong_answer_refused(self):
        with tempfile.NamedTemporaryFile("w+") as f:
            f.write("something else\n")
            f.flush()
            # A regular file stands in for the terminal: the prompt is appended, the first line is read.
            with open(f.name, "w") as w:
                w.write("not-the-slug\n")
            with self.assertRaises(AuthorizationError):
                sshclient.operator_confirm("x", "lumen-cafe", tty_path=f.name, env={})


if __name__ == "__main__":
    unittest.main()
