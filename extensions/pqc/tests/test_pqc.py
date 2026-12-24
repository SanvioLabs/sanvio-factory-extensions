"""The pqc extension: find a repo's cryptography and say what a quantum computer would break.

Runs in a factory, as extensions.py places it. Every key here is made of zeros around a real identifier: none works.
Standard library only, Python 3.9+.
"""
import base64
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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

    def test_ignore_needs_a_reason(self):
        self.assertEqual(pqc.find("a.py", "hashlib.md5(x)  # pqc: ignore cache key"), ([], 1))
        self.assertEqual(len(pqc.find("a.py", "hashlib.md5(x)  # pqc: ignore")[0]), 1)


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


if __name__ == "__main__":
    unittest.main()
