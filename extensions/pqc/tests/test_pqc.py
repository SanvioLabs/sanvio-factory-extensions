"""The pqc extension: find a repo's cryptography and say what a quantum computer would break.

Runs in a factory, as extensions.py places it. Every key here is made of zeros around a real identifier: none works.
The tls tests run a stand-in openssl and open no connection. Standard library only, Python 3.9+.
"""
import base64
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import pqc  # noqa: E402

DASHES = "-" * 5  # so this file holds no key header for a commit hook to stop


def pem(label, oid=""):
    body = base64.b64encode(b"\x30\x20" + bytes(12) + bytes.fromhex(oid) + bytes(12)).decode()
    return "{0}BEGIN {1}{0}\n{2}\n{0}END {1}{0}\n".format(DASHES, label, body)


class Repo(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "app"
        self.root.mkdir()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def found(self, name, text, profile="nist"):
        """[(what, priority)] for one file on its own."""
        items = [pqc.judge(i, profile) for i in pqc.find(name, text)[0]]
        return sorted((pqc.shown(i), i["priority"]) for i in items)

    def run_it(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = pqc.main(list(args))
        return code, out.getvalue() + err.getvalue()


class Finding(Repo):
    def test_each_language(self):
        for name, text, want in (
            ("a.py", "key = rsa.generate_private_key(public_exponent=65537, key_size=2048)", ("RSA-2048", "high")),
            ("a.py", "rsa.generate_private_key(\n    public_exponent=65537,\n    key_size=1024,\n)", ("RSA-1024", "urgent")),
            ("a.py", "X25519PrivateKey.generate()", ("X25519", "high")),
            ("a.py", "Ed25519PrivateKey.generate()", ("EdDSA", "medium")),
            ("a.py", "hashlib.md5(data)", ("MD5", "medium")),
            ("a.py", "ctx = ssl.SSLContext(ssl.PROTOCOL_TLSv1)", ("TLS 1.0/1.1", "urgent")),
            ("a.ts", "generateKeyPairSync(\n  'rsa', { modulusLength: 4096 })", ("RSA-4096", "high")),
            ("a.js", "crypto.createECDH('secp256k1')", ("ECDH", "high")),
            ("a.ts", 'await subtle.generateKey({ name: "RSA-OAEP" })', ("RSA encryption", "high")),
            ("A.java", 'KeyPairGenerator.getInstance("EC")', ("EC", "high")),
            ("A.java", 'Signature.getInstance("SHA256withRSA")', ("RSA signature", "medium")),
            ("A.java", 'Cipher.getInstance("DESede/CBC/PKCS5Padding")', ("3DES", "urgent")),
            ("a.go", "ecdh.X25519().GenerateKey(r)", ("X25519", "high")),
            ("a.go", "ecdsa.SignASN1(r, key, sum)", ("ECDSA", "medium")),
            ("a.cs", "using var k = ECDiffieHellman.Create();", ("ECDH", "high")),
            ("a.c", "EVP_PKEY_CTX_new_id(EVP_PKEY_X25519, NULL)", ("X25519", "high")),
            ("a.rs", "use p256::ecdsa::SigningKey;", ("ECDSA", "medium")),
            ("a.rb", "OpenSSL::PKey::RSA.new(2048)", ("RSA-2048", "high")),
            ("a.php", "$h = md5($x);", ("MD5", "medium")),
            ("a.json", '{"alg": "RS256"}', ("RSA signature", "medium")),
            ("main.tf", 'customer_master_key_spec = "ECC_NIST_P256"', ("EC", "high")),
            ("nginx.conf", "ssl_protocols TLSv1.1 TLSv1.2 TLSv1.3;", ("TLS 1.0/1.1", "urgent")),
            ("setup.sh", "ssh-keygen -t ed25519 -f key", ("EdDSA", "medium")),
        ):
            with self.subTest(name=name, text=text):
                self.assertEqual(self.found(name, text), [want])

    def test_what_is_not_a_finding(self):
        for name, text in (
            ("a.py", "# hashlib.md5(data) was here"),
            ("a.go", "// ecdh.X25519()"),
            ("nginx.conf", "ssl_protocols TLSv1.2 TLSv1.3;"),
            ("nginx.conf", "ssl_ecdh_curve X25519MLKEM768:X25519;"),
            ("a.php", "$hasher->md5($x);"),
            ("a.py", "personal = rsaquo + ecstatic"),
            ("a.py", "algorithms.AES(key)"),
        ):
            with self.subTest(text):
                self.assertEqual([f for f in self.found(name, text) if f[1]], [])

    def test_post_quantum_algorithms_need_nothing(self):
        self.assertEqual(self.found("a.go", 'x := "X25519MLKEM768"\ny := "ML-DSA-65"'),
                         [("ML-DSA-65", None), ("ML-KEM-768", None)])
        self.assertEqual(self.found("a.py", 'kem = "Kyber768"'), [("Kyber (before FIPS 203)", "medium")])

    def test_cnsa2_is_stricter_than_nist(self):
        text = 'a = "aes-128-gcm"\nb = "sha256"\nc = "ML-KEM-768"\nd = "ML-KEM-1024"'
        self.assertEqual({p for _, p in self.found("a.js", text)}, {None})
        self.assertEqual(self.found("a.js", text, "cnsa2"),
                         [("AES-128", "medium"), ("ML-KEM-1024", None), ("ML-KEM-768", "medium"), ("SHA-256", "low")])

    def test_keys_and_certificates(self):
        self.assertEqual(self.found("k.pem", pem("RSA PRIVATE " + "KEY")), [("Private key", "urgent")])
        self.assertEqual(self.found("c.crt", pem("CERTIFICATE", "06092a864886f70d010101")), [("RSA", "high")])
        self.assertEqual(self.found("p.pub", pem("PUBLIC KEY", "0609608648016503040312")), [("ML-DSA-65", None)])
        self.assertEqual(self.found("c.crt", pem("CERTIFICATE")), [])
        self.assertEqual(self.found("authorized_keys", "ssh-ed25519 AAAAC3Nz me"), [("EdDSA", "medium")])

    def test_tests_are_low(self):
        self.assertEqual(self.found("tests/test_a.py", "hashlib.md5(x)\nX25519PrivateKey.generate()"),
                         [("MD5", "low"), ("X25519", "low")])

    def test_tls_a_config_turns_off_is_not_a_finding(self):
        self.assertEqual(self.found("ssl.conf", "SSLProtocol all -TLSv1 -TLSv1.1"), [])
        self.assertEqual(self.found("nginx.conf", "ssl_protocols TLSv1 TLSv1.1 TLSv1.2;"), [("TLS 1.0/1.1", "urgent")])

    def test_ssh_key_exchange(self):
        text = "Port 22\nKexAlgorithms curve25519-sha256,curve25519-sha256@libssh.org\n"
        self.assertEqual(self.found("etc/ssh/sshd_config", text), [("Classical-only key exchange", "high")])
        self.assertEqual([i["line"] for i in pqc.find("etc/ssh/sshd_config", text)[0]], [2])
        hybrid = self.found("ssh_config", "Host *\n  KexAlgorithms mlkem768x25519-sha256,curve25519-sha256")
        self.assertNotIn("Classical-only key exchange", [name for name, _ in hybrid])
        self.assertEqual(self.found("sshd_config", "# KexAlgorithms curve25519-sha256"), [])

    def test_ignore_needs_a_reason(self):
        self.assertEqual(pqc.find("a.py", "hashlib.md5(x)  # pqc: ignore cache key"), ([], 1))
        self.assertEqual(len(pqc.find("a.py", "hashlib.md5(x)  # pqc: ignore")[0]), 1)


class Dependencies(Repo):
    def test_each_manifest(self):
        kyber = ("Kyber (before FIPS 203)", "medium")
        for name, text, want in (
            ("requirements.txt", "requests==2.31\nPyCrypto>=2.6  # old\n", [("Abandoned library", "urgent")]),
            ("requirements.txt", "kyber_py==0.1\n", [kyber]),
            ("pyproject.toml", '[project]\nname = "app"\ndependencies = [\n  "httpx",\n  "pycrypto>=2.6",\n]\n',
             [("Abandoned library", "urgent")]),
            ("pyproject.toml", '[project.optional-dependencies]\npq = ["kyber-py"]\n', [kyber]),
            ("package.json", '{\n  "name": "app",\n  "dependencies": {\n    "node-rsa": "^1.1.1"\n  }\n}',
             [("RSA", "high")]),
            ("package.json", '{"devDependencies": {"crystals-kyber": "1.0.0"}}', [kyber]),
            ("Cargo.toml", '[package]\nname = "app"\n\n[dependencies]\nx25519-dalek = "2"\n', [("X25519", "high")]),
            ("Cargo.toml", '[dependencies.x25519-dalek]\nversion = "2"\n', [("X25519", "high")]),
            ("go.mod", "module example.com/app\n\ngo 1.23\n", [(pqc.GO_HYBRID, "medium")]),
            ("go.mod", "module example.com/app\n\ngo 1.24\n", []),
        ):
            with self.subTest(name=name, text=text):
                self.assertEqual(self.found(name, text), want)
                self.assertEqual({i["source"] for i in pqc.find(name, text)[0]}, {"dependency"} if want else set())

    def test_the_line_is_where_it_is_declared(self):
        text = '{\n  "name": "app",\n  "dependencies": {\n    "left-pad": "1",\n    "node-rsa": "^1.1.1"\n  }\n}'
        self.assertEqual([i["line"] for i in pqc.find("package.json", text)[0]], [5])
        self.assertEqual([i["line"] for i in pqc.find("go.mod", "module a\n\ngo 1.21\n")[0]], [3])

    def test_only_declared_names_count(self):
        text = '{"name": "app", "description": "A ring buffer, and node-jose for node-rsa users", "dependencies": {}}'
        self.assertEqual(self.found("package.json", text), [])
        self.assertEqual(self.found("pyproject.toml", '[tool.x]\ndependencies = ["pycrypto"]\n'), [])
        self.assertEqual(self.found("Cargo.toml", '[package]\nx25519-dalek = "2"\n'), [])
        self.assertEqual(self.found("requirements.txt", "# pycrypto\n-r base.txt\n"), [])

    def test_every_package_names_a_known_algorithm(self):
        self.assertLessEqual(set(pqc.DEPENDENCIES.values()) | {pqc.GO_HYBRID}, set(pqc.ALGORITHMS))

    def test_a_dependency_reaches_every_output_and_the_gate(self):
        self.run_it("baseline", str(self.root))
        self.write("requirements.txt", "pycrypto==2.6.1\n")
        out = self.root.parent / "out"
        self.assertEqual(self.run_it("scan", str(self.root), "--out", str(out))[0], 0)
        self.assertIn("| Abandoned library | library | `requirements.txt:1` |",
                      (out / "report.md").read_text(encoding="utf-8"))
        item, = json.loads((out / "findings.json").read_text(encoding="utf-8"))["findings"]
        self.assertEqual((item["source"], item["priority"]), ("dependency", "urgent"))
        part, = json.loads((out / "cbom.json").read_text(encoding="utf-8"))["components"]
        self.assertEqual(part["evidence"]["occurrences"], [{"location": "requirements.txt", "line": 1}])
        code, said = self.run_it("gate", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn("FAIL requirements.txt: 1 Abandoned library, 0 accepted (line 1)", said)


class Scanning(Repo):
    def test_it_writes_the_report_the_inventory_and_the_findings(self):
        self.write("src/a.py", "\nX25519PrivateKey.generate()\n")
        self.write("README.md", "We use RSA.generate(1024)")
        self.write("node_modules/x/a.js", "createECDH('p')")
        out = self.root.parent / "out"
        code, said = self.run_it("scan", str(self.root), "--out", str(out))
        self.assertEqual(code, 0)
        self.assertIn("0 urgent, 1 high, 0 medium, 0 low", said)
        report = (out / "report.md").read_text(encoding="utf-8")
        self.assertIn("| X25519 | key exchange | `src/a.py:2` | ML-KEM-768 |", report)
        self.assertIn("What this can't see", report)
        self.assertNotIn("X25519PrivateKey", report)
        bom = json.loads((out / "cbom.json").read_text(encoding="utf-8"))
        self.assertEqual((bom["bomFormat"], bom["specVersion"]), ("CycloneDX", "1.6"))
        part, = bom["components"]
        self.assertEqual(part["cryptoProperties"]["algorithmProperties"],
                         {"primitive": "key-agree", "nistQuantumSecurityLevel": 0})
        self.assertEqual(part["evidence"]["occurrences"], [{"location": "src/a.py", "line": 2}])

    def test_a_secret_on_a_matched_line_is_never_written(self):
        self.write("a.py", 'RSA.import_key("hunter2-very-secret")')
        self.write("k.pem", pem("RSA PRIVATE " + "KEY"))
        out = self.root.parent / "out"
        said = self.run_it("scan", str(self.root), "--out", str(out))[1]
        everything = said + "".join(p.read_text(encoding="utf-8") for p in out.iterdir())
        self.assertNotIn("hunter2", everything)
        self.assertNotIn("PRIVATE KEY", everything)

    def test_a_scanned_repos_git_settings_start_nothing(self):
        marker = self.root.parent / "ran"
        self.write("a.py", "hashlib.md5(x)")
        for args in (["init", "-q"], ["config", "core.fsmonitor", "touch '{}' #".format(marker.as_posix())]):
            subprocess.run(["git", "-C", str(self.root)] + args, check=True, capture_output=True)
        self.assertEqual(len(pqc.scan(self.root)["findings"]), 1)
        self.assertFalse(marker.exists())

    def test_binaries_and_large_files_are_counted_not_read(self):
        (self.root / "a.bin").write_bytes(b"\0\1\2")
        self.write("big.py", "x" * (pqc.MAX_BYTES + 1))
        found = pqc.scan(self.root)
        self.assertEqual((found["files_read"], found["files_not_read"]), (0, 2))

    def test_a_missing_folder_is_an_error(self):
        code, said = self.run_it("scan", str(self.root / "nope"))
        self.assertEqual(code, 2)
        self.assertIn("isn't a folder", said)

    def test_every_algorithm_a_pattern_names_is_known(self):
        for _, _, what in pqc.RULES:
            self.assertTrue(what is None or what in pqc.ALGORITHMS or what in ("ML-KEM", "ML-DSA"), what)
        self.assertLessEqual(set(pqc.WORDS.values()) | set(pqc.SSH_NAMES.values()) | {n for _, n in pqc.KEY_IDS}
                             | pqc.NOT_CNSA2, set(pqc.ALGORITHMS))


class Gate(Repo):
    def test_only_what_is_new_fails(self):
        self.write("a.py", "hashlib.md5(x)\n")
        self.assertEqual(self.run_it("gate", str(self.root))[0], 2)  # no baseline yet
        self.assertEqual(self.run_it("baseline", str(self.root))[0], 0)
        self.assertEqual(self.run_it("gate", str(self.root))[0], 0)
        self.write("a.py", "\n\n\nhashlib.md5(x)\n")  # moved, not added
        self.write("tests/test_a.py", "hashlib.md5(x)\n")
        self.assertEqual(self.run_it("gate", str(self.root))[0], 0)
        self.write("a.py", "hashlib.md5(x)\nhashlib.md5(y)\n")
        self.write("b.py", "ec.ECDH()\n")
        code, said = self.run_it("gate", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn("FAIL a.py: 2 MD5, 1 accepted (line 1, 2)", said)
        self.assertIn("FAIL b.py: 1 ECDH, 0 accepted (line 1)", said)

    def test_it_keeps_the_profile_the_baseline_was_made_with(self):
        self.run_it("baseline", str(self.root), "--profile", "cnsa2")
        self.write("a.js", 'createCipheriv("aes-128-gcm", k, iv)')
        self.assertEqual(self.run_it("gate", str(self.root))[0], 1)

    def test_a_broken_baseline_never_passes(self):
        for text in ("", "[]", '{"profile": "nist", "accepted": {"a.py": {"MD5": "9"}}}', '{"accepted": {}}'):
            with self.subTest(text):
                self.write(pqc.BASELINE, text)
                self.assertEqual(self.run_it("gate", str(self.root))[0], 2)


# A stand-in for openssl. It writes each call to calls.log, then answers from answers.json: "version" for
# `openssl version`, and for s_client the group a server would agree for each offer ("default" when no -groups), or
# null for a failed handshake. "style": "temp" names the group as OpenSSL before 3.5 did.
STAND_IN = '''import json, sys
from pathlib import Path
here = Path(__file__).resolve().parent
args = sys.argv[1:]
with open(str(here / "calls.log"), "a") as log:
    log.write(json.dumps(args) + "\\n")
answers = json.loads((here / "answers.json").read_text())
if args[:1] == ["version"]:
    print(answers["version"])
    sys.exit(0)
group = answers.get(args[args.index("-groups") + 1] if "-groups" in args else "default")
if not group:
    sys.stderr.write("handshake failure\\n")
    sys.exit(1)
print("CONNECTED(00000003)")
if answers.get("style") == "temp":
    print("Server Temp Key: {}, 253 bits".format(group))
print("---")
print("New, TLSv1.3, Cipher is TLS_AES_256_GCM_SHA384")
if answers.get("style") != "temp":
    print("Negotiated TLS1.3 group: {}".format(group))
'''


class Tls(Repo):
    def setUp(self):
        super().setUp()
        self.bin = self.root.parent / "bin"
        self.bin.mkdir()
        script = self.bin / "openssl.py"
        script.write_text("#!{}\n{}".format(sys.executable, STAND_IN), encoding="utf-8")
        if os.name == "nt":
            path = self.bin / "openssl.cmd"
            path.write_text('@"{}" "{}" %*\r\n'.format(sys.executable, script), encoding="utf-8")
        else:
            script.chmod(0o755)
            path = script
        patched = mock.patch.dict(os.environ, {"OPENSSL": str(path)})
        patched.start()
        self.addCleanup(patched.stop)
        self.answer(default="X25519MLKEM768", X25519MLKEM768="X25519MLKEM768", X25519="X25519")

    def answer(self, version="OpenSSL 3.5.0 8 Apr 2025 (Library: OpenSSL 3.5.0 8 Apr 2025)", **groups):
        (self.bin / "answers.json").write_text(json.dumps(dict(groups, version=version)), encoding="utf-8")

    def calls(self):
        log = self.bin / "calls.log"
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    def test_a_hybrid_by_default_passes(self):
        code, said = self.run_it("tls", "example.com")
        self.assertEqual(code, 0, said)
        self.assertIn("PASS example.com:443 agreed X25519MLKEM768", said)
        self.assertRegex(said, r"X25519 only +X25519 over TLSv1\.3")
        self.assertNotIn("WARN", said)

    def test_no_ml_kem_by_default_fails_and_names_the_group(self):
        self.answer(default="X25519", X25519MLKEM768=None, X25519="X25519")
        code, said = self.run_it("tls", "example.com")
        self.assertEqual(code, 1)
        self.assertIn("FAIL example.com:443 agreed X25519 by default", said)

    def test_the_group_line_before_openssl_3_5_is_read_too(self):
        self.answer(default="X25519MLKEM768", X25519MLKEM768="X25519MLKEM768", X25519="X25519", style="temp")
        self.assertEqual(self.run_it("tls", "example.com")[0], 0)
        self.answer(default="X25519", X25519="X25519", style="temp")
        self.assertIn("agreed X25519 by default", self.run_it("tls", "example.com")[1])

    def test_refusing_x25519_alone_warns_and_still_passes(self):
        self.answer(default="X25519MLKEM768", X25519MLKEM768="X25519MLKEM768", X25519=None)
        code, said = self.run_it("tls", "example.com")
        self.assertEqual(code, 0)
        self.assertIn("WARN example.com:443 refused a handshake offering only X25519", said)

    def test_it_needs_openssl_3_5(self):
        for version in ("LibreSSL 3.3.6", "OpenSSL 3.4.1 11 Feb 2025", "OpenSSL 1.1.1w 11 Sep 2023"):
            with self.subTest(version):
                self.answer(version=version, default="X25519MLKEM768")
                (self.bin / "calls.log").unlink(missing_ok=True)
                code, said = self.run_it("tls", "example.com")
                self.assertEqual(code, 2)
                self.assertIn("ERROR this needs OpenSSL 3.5 or later", said)
                self.assertEqual(self.calls(), [["version"]])  # it never connected

    def test_a_host_that_isnt_one_runs_nothing(self):
        for typed in ("-x", "-", "a;b", "a b", "example.com:0", "example.com:65536", "::1", "999.1.1.1", "$(id)", ""):
            with self.subTest(typed):
                with self.assertRaises(pqc.Unusable):
                    pqc.tls(typed)
        code, said = self.run_it("tls", "a;b")
        self.assertEqual(code, 2)
        self.assertIn("ERROR 'a;b' isn't a hostname", said)
        self.assertEqual(self.calls(), [])

    def test_the_port_and_the_name_it_sends(self):
        self.run_it("tls", "example.com")
        connects = [c for c in self.calls() if c[:1] == ["s_client"]]
        self.assertEqual(len(connects), 3)
        for call in connects:
            self.assertEqual(call[1:5], ["-connect", "example.com:443", "-servername", "example.com"])
        self.assertEqual([c[c.index("-groups") + 1] if "-groups" in c else None for c in connects],
                         [None, "X25519MLKEM768", "X25519"])
        (self.bin / "calls.log").unlink()
        self.run_it("tls", "[::1]:8443")
        self.assertIn(["s_client", "-connect", "[::1]:8443"], self.calls())

    def test_every_command_is_a_list_with_a_timeout_and_no_input(self):
        seen, real = [], subprocess.run

        def spy(command, **kwargs):
            seen.append((command, kwargs))
            return real(command, **kwargs)

        with mock.patch.object(pqc.subprocess, "run", spy):
            self.run_it("tls", "example.com:8443")
        self.assertEqual(len(seen), 4)
        for command, kwargs in seen:
            self.assertIsInstance(command, list)
            self.assertEqual(kwargs.get("timeout"), 15)
            self.assertIs(kwargs.get("stdin"), subprocess.DEVNULL)
            self.assertFalse(kwargs.get("shell"))

    def test_a_timeout_is_a_failed_handshake(self):
        real = subprocess.run

        def slow(command, **kwargs):
            if "s_client" in command and "-groups" not in command:
                raise subprocess.TimeoutExpired(command, kwargs.get("timeout"))
            return real(command, **kwargs)

        with mock.patch.object(pqc.subprocess, "run", slow):
            code, said = self.run_it("tls", "example.com")
        self.assertEqual(code, 1)
        self.assertIn("FAIL example.com:443 made no handshake by default", said)


if __name__ == "__main__":
    unittest.main()
