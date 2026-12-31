#!/usr/bin/env python3
"""Find the cryptography in a repo and say what a quantum computer would break.

    ./factory pqc scan projects/app                  # writes a report, an inventory and the findings
    ./factory pqc scan projects/app --profile cnsa2  # against NSA's CNSA 2.0 instead of NIST
    ./factory pqc baseline projects/app              # accept what's there today
    ./factory pqc gate projects/app                  # exit 1 on anything weak that's new since then
    ./factory pqc tls example.com[:443]              # exit 1 if the server doesn't agree an ML-KEM key exchange

The scan reads files as text and matches patterns: it runs nothing it scans, opens no connection, and never prints a
line it matched, only the file, the line number and what was found. A pattern can be wrong both ways, so a finding is
a place to look, and a clean scan isn't proof. It can't see cryptography outside the repo, such as a load balancer's.

tls is the only command that opens a connection, and only to the host the person typed. It runs OpenSSL 3.5 or later
($OPENSSL, then the one on PATH, then Homebrew's openssl@3) three times: with OpenSSL's default groups, offering only
X25519MLKEM768, and offering only X25519. It checks key exchange only, not the certificate.

The scan writes to .sanvio/pqc/<name>/ in the factory, which git ignores: report.md to read, cbom.json (CycloneDX 1.6)
for other tools, findings.json for the pqc-review skill. A line holding "pqc: ignore <why>" is left out and counted.
The baseline is pqc-baseline.json in the scanned repo, to commit there.

Standard library only, Python 3.9+. docs/pqc.md has more.
"""
import argparse
import base64
import binascii
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# What a person types to run this. A factory from before 2027.01 has no ./factory.
TYPED = "./factory pqc" if (ROOT / "factory").is_file() else "python3 scripts/pqc.py"
BASELINE = "pqc-baseline.json"
MAX_BYTES = 1_000_000
SKIP_DIRS = {".git", "node_modules", "vendor", "dist", "build", "target", ".venv", "venv", "__pycache__", ".tox",
             "site-packages", "third_party", ".next", "coverage", ".sanvio", ".loop"}
PROSE = {".md", ".rst", ".txt", ".adoc", ".html", ".css", ".svg", ".csv", ".lock", ".map", ".ipynb",
         ".ronn", ".1", ".5", ".8"}
SKIP_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "go.sum", BASELINE}
IGNORE = re.compile(r"pqc:\s*ignore\s+\S")
TESTS = re.compile(r"(^|/)(tests?|__tests__|spec|fixtures|testdata)/|(^|/)test_[^/]*$|[._-](test|spec)\.[^/]+$|_test\.go$",
                   re.I)

# What each algorithm is. status: broken (weak today, on ordinary computers), quantum (a large quantum computer breaks
# it), safe. level is NIST's post-quantum security category, 0 for none.
#                      kind            CycloneDX primitive  status    level
ALGORITHMS = {
    "RSA":            ("key pair",     "pke",          "quantum", 0),
    "RSA encryption": ("encryption",   "pke",          "quantum", 0),
    "RSA signature":  ("signature",    "signature",    "quantum", 0),
    "EC":             ("key pair",     "key-agree",    "quantum", 0),
    "ECDH":           ("key exchange", "key-agree",    "quantum", 0),
    "X25519":         ("key exchange", "key-agree",    "quantum", 0),
    "X448":           ("key exchange", "key-agree",    "quantum", 0),
    "DH":             ("key exchange", "key-agree",    "quantum", 0),
    "ECDSA":          ("signature",    "signature",    "quantum", 0),
    "EdDSA":          ("signature",    "signature",    "quantum", 0),
    "DSA":            ("signature",    "signature",    "broken",  0),
    "MD5":            ("hash",         "hash",         "broken",  0),
    "SHA-1":          ("hash",         "hash",         "broken",  0),
    "DES":            ("cipher",       "block-cipher", "broken",  0),
    "3DES":           ("cipher",       "block-cipher", "broken",  0),
    "RC4":            ("cipher",       "stream-cipher", "broken", 0),
    "AES-128":        ("cipher",       "block-cipher", "safe",    1),
    "AES-192":        ("cipher",       "block-cipher", "safe",    3),
    "SHA-256":        ("hash",         "hash",         "safe",    2),
    "ML-KEM-512":     ("key exchange", "kem",          "safe",    1),
    "ML-KEM-768":     ("key exchange", "kem",          "safe",    3),
    "ML-KEM-1024":    ("key exchange", "kem",          "safe",    5),
    "ML-DSA-44":      ("signature",    "signature",    "safe",    2),
    "ML-DSA-65":      ("signature",    "signature",    "safe",    3),
    "ML-DSA-87":      ("signature",    "signature",    "safe",    5),
    "SLH-DSA":        ("signature",    "signature",    "safe",    None),
    "LMS/XMSS":       ("signature",    "signature",    "safe",    None),
    "Kyber (before FIPS 203)":     ("key exchange", "kem",       "draft", None),
    "Dilithium (before FIPS 204)": ("signature",    "signature", "draft", None),
    "TLS 1.0/1.1":    ("protocol",     None,           "broken",  0),
    "TLS 1.2":        ("protocol",     None,           "quantum", 0),
    "Private key":    ("key file",     None,           "exposed", None),
    "Classical-only key exchange": ("key exchange", "key-agree", "quantum", 0),
    "Abandoned library":           ("library",      "unknown",   "broken",  None),
    "hybrid TLS not Go's default before 1.24": ("TLS default", "key-agree", "quantum", 0),
}
# CNSA 2.0 allows only the largest sizes, and none of these, though NIST does.
NOT_CNSA2 = {"AES-128", "AES-192", "SHA-256", "ML-KEM-512", "ML-KEM-768", "ML-DSA-44", "ML-DSA-65", "SLH-DSA"}

# What a word in code means. Looked up in lowercase, without spaces, dashes or underscores.
WORDS = {"rsa": "RSA", "rsapss": "RSA signature", "rsassapkcs1v15": "RSA signature", "rsaoaep": "RSA encryption",
         "ec": "EC", "ecdsa": "ECDSA", "ecdh": "ECDH", "ecdiffiehellman": "ECDH", "dsa": "DSA", "dh": "DH",
         "diffiehellman": "DH", "x25519": "X25519", "xdh": "X25519", "x448": "X448", "ed25519": "EdDSA",
         "ed448": "EdDSA", "eddsa": "EdDSA", "md5": "MD5", "sha1": "SHA-1", "des": "DES", "desede": "3DES",
         "tripledes": "3DES", "des3": "3DES", "rc4": "RC4", "arc4": "RC4", "arcfour": "RC4"}

PY, JS = (".py", ".pyi"), (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".mts", ".vue", ".svelte")
JVM, GO, NET = (".java", ".kt", ".kts", ".scala", ".groovy"), (".go",), (".cs", ".vb", ".fs")
C, RUST, RUBY, PHP = (".c", ".h", ".cc", ".cpp", ".hpp", ".cxx", ".m", ".mm"), (".rs",), (".rb",), (".php",)
SHELL = (".sh", ".bash", ".zsh", ".ps1", ".bat", ".yml", ".yaml", ".mk", "Dockerfile", "Makefile")
TF = (".tf", ".tfvars", ".hcl")
SSH_CONF = ("sshd_config", "ssh_config")
CONFIG = (".conf", ".cnf", ".cfg", ".ini", ".json", ".toml", ".xml", ".properties", ".config", ".yml", ".yaml") + TF
ANY = None
Q = r"""["'`]"""

# (where it applies, the pattern, the algorithm). An algorithm of None is read from the pattern's group through WORDS.
RULES = [
    # Python: cryptography, PyCryptodome, hashlib, ssl
    (PY, r"\brsa\.generate_private_key\s*\(", "RSA"),
    (PY, r"\bRSA\.(?:generate|import_key|importKey|construct)\s*\(", "RSA"),
    (PY, r"\bpadding\.PKCS1v15\s*\(", "RSA"),
    (PY, r"\bPKCS1_OAEP\.new\s*\(|\bpadding\.OAEP\s*\(", "RSA encryption"),
    (PY, r"\bpadding\.PSS\s*\(|\bpkcs1_15\.new\s*\(", "RSA signature"),
    (PY, r"\bec\.generate_private_key\s*\(|\bECC\.(?:generate|import_key)\s*\(", "EC"),
    (PY, r"\bec\.ECDH\s*\(", "ECDH"),
    (PY, r"\bec\.ECDSA\s*\(", "ECDSA"),
    (PY, r"\b(X25519|X448|Ed25519|Ed448)PrivateKey\.(?:generate|from_private_bytes)\s*\(", None),
    (PY, r"\bdh\.generate_parameters\s*\(|\bDHParameterNumbers\s*\(", "DH"),
    (PY, r"\bdsa\.generate_private_key\s*\(|\bDSA\.generate\s*\(", "DSA"),
    (PY, r"\bhashlib\.(md5|sha1)\b|\bhashes\.(MD5|SHA1)\s*\(", None),
    (PY, r"\balgorithms\.(TripleDES|ARC4)\s*\(|\b(DES3|DES|ARC4)\.new\s*\(", None),
    (PY, r"\bPROTOCOL_TLSv1(?:_1)?\b|\bTLSVersion\.TLSv1(?:_1)?\b", "TLS 1.0/1.1"),
    (PY, r"\bPROTOCOL_TLSv1_2\b|\bmaximum_version\s*=\s*(?:ssl\.)?TLSVersion\.TLSv1_2\b", "TLS 1.2"),
    # JavaScript and TypeScript: node:crypto, WebCrypto
    (JS, r"\bgenerateKeyPair(?:Sync)?\s*\(\s*" + Q + r"(rsa-pss|rsa|ec|dsa|dh|ed25519|ed448|x25519|x448)" + Q, None),
    (JS, r"\bcreateECDH\s*\(", "ECDH"),
    (JS, r"\b(?:create|get)DiffieHellman(?:Group)?\s*\(", "DH"),
    (JS, r"\b(?:publicEncrypt|privateDecrypt)\s*\(|\bnew\s+NodeRSA\s*\(", "RSA encryption"),
    (JS, r"\bcreate(?:Sign|Verify)\s*\(\s*" + Q + r"RSA-", "RSA signature"),
    (JS, r"\bcreateHash\s*\(\s*" + Q + r"(md5|sha-?1)" + Q, None),
    (JS, r"\bname\s*:\s*" + Q + r"(RSA-OAEP|RSA-PSS|RSASSA-PKCS1-v1_5|ECDSA|ECDH|Ed25519|X25519)" + Q, None),
    (JS, r"\bmaxVersion\s*:\s*" + Q + r"TLSv1\.2" + Q, "TLS 1.2"),
    # Java, Kotlin, Scala: JCA
    (JVM, r"\bKeyPairGenerator\.getInstance\s*\(\s*\"(RSA|ECDSA|ECDH|EC|DSA|DH|DiffieHellman|XDH|X25519|X448|Ed25519|EdDSA)\"",
     None),
    (JVM, r"\bKeyAgreement\.getInstance\s*\(\s*\"(ECDH|DH|DiffieHellman|XDH|X25519|X448)\"", None),
    (JVM, r"\bSignature\.getInstance\s*\(\s*\"[A-Za-z0-9/-]*withRSA\b", "RSA signature"),
    (JVM, r"\bSignature\.getInstance\s*\(\s*\"[A-Za-z0-9/-]*with(ECDSA|DSA)\b", None),
    (JVM, r"\bCipher\.getInstance\s*\(\s*\"RSA\b", "RSA encryption"),
    (JVM, r"\bCipher\.getInstance\s*\(\s*\"(DESede|DES|RC4|ARCFOUR)\b", None),
    (JVM, r"\bMessageDigest\.getInstance\s*\(\s*\"(MD5|SHA-?1)\"", None),
    # Go
    (GO, r"\brsa\.GenerateKey\s*\(", "RSA"),
    (GO, r"\brsa\.(?:En|De)crypt(?:OAEP|PKCS1v15)\s*\(", "RSA encryption"),
    (GO, r"\brsa\.(?:Sign|Verify)(?:PSS|PKCS1v15)\s*\(", "RSA signature"),
    (GO, r"\becdsa\.(?:GenerateKey|SignASN1|Sign|VerifyASN1|Verify)\s*\(", "ECDSA"),
    (GO, r"\becdh\.P(?:256|384|521)\s*\(", "ECDH"),
    (GO, r"\becdh\.X25519\s*\(|\bcurve25519\.(?:X25519|ScalarMult|ScalarBaseMult)\s*\(", "X25519"),
    (GO, r"\bed25519\.(?:GenerateKey|Sign|Verify|NewKeyFromSeed)\s*\(", "EdDSA"),
    (GO, r"\b(md5|sha1)\.(?:New|Sum)\s*\(|\b(rc4|des)\.New(?:TripleDES)?Cipher\s*\(", None),
    (GO, r"\btls\.VersionTLS1[01]\b", "TLS 1.0/1.1"),
    (GO, r"\bMaxVersion\s*:\s*tls\.VersionTLS12\b", "TLS 1.2"),
    # .NET
    (NET, r"\bRSA\.Create\s*\(|\bRSACryptoServiceProvider\b|\bRSACng\b", "RSA"),
    (NET, r"\b(ECDsa|ECDiffieHellman|DSA)(?:\.Create\s*\(|Cng\b|CryptoServiceProvider\b)", None),
    (NET, r"\b(MD5|SHA1|DES|TripleDES)(?:\.Create\s*\(|\.HashData\s*\(|CryptoServiceProvider\b)", None),
    (NET, r"\bSslProtocols\.(?:Tls11|Tls)\b", "TLS 1.0/1.1"),
    # C and C++: OpenSSL
    (C, r"\bRSA_generate_key(?:_ex)?\s*\(|\bEVP_PKEY_RSA\b|\bEVP_RSA_gen\s*\(", "RSA"),
    (C, r"\bEC_KEY_(?:new|generate)\w*\s*\(|\bEVP_PKEY_EC\b|\bEVP_EC_gen\s*\(", "EC"),
    (C, r"\bECDH_compute_key\s*\(", "ECDH"),
    (C, r"\bECDSA_(?:do_)?(?:sign|verify)\w*\s*\(", "ECDSA"),
    (C, r"\bDH_(?:generate_key|generate_parameters\w*|compute_key)\s*\(|\bEVP_PKEY_DH\b", "DH"),
    (C, r"\bEVP_PKEY_(X25519|X448|ED25519|ED448)\b", None),
    (C, r"\bEVP_(md5|sha1|rc4|des)(?:_\w+)?\s*\(", None),
    # Rust, Ruby, PHP
    (RUST, r"\bRsaPrivateKey::new\s*\(|\bRsa::generate\s*\(", "RSA"),
    (RUST, r"\b(?:p256|p384|p521|k256)::ecdsa\b", "ECDSA"),
    (RUST, r"\b(?:p256|p384|p521|k256)::ecdh\b", "ECDH"),
    (RUST, r"\bx25519_dalek::", "X25519"),
    (RUST, r"\bed25519_dalek::", "EdDSA"),
    (RUBY, r"\bOpenSSL::PKey::(RSA|EC|DSA|DH)\b", None),
    (RUBY, r"\bDigest::(MD5|SHA1)\b", None),
    (PHP, r"\bopenssl_(?:public|private)_(?:en|de)crypt\s*\(", "RSA encryption"),
    (PHP, r"\bOPENSSL_KEYTYPE_(RSA|EC|DSA|DH)\b", None),
    (PHP, r"(?<![\w>:$])(md5|sha1)\s*\(", None),
    # Tokens, in code or settings
    (ANY, Q + r"(?:RS|PS)(?:256|384|512)" + Q, "RSA signature"),
    (ANY, Q + r"ES(?:256K?|384|512)" + Q, "ECDSA"),
    # Infrastructure as code, servers, SSH and command lines
    (TF, r"\b(?:customer_master_key_spec|key_spec|key_algorithm|algorithm)\s*=\s*\"(RSA|ECDSA|ED25519)", None),
    (TF, r"\b(?:customer_master_key_spec|key_spec|key_algorithm)\s*=\s*\"(EC)C?_", None),
    (CONFIG, r"(?i)\b(?:ssl_protocols|SSLProtocol|min(?:imum)?_?(?:tls|protocol)_?version)\b[^\n;]*?(?<!-)\bTLSv?1(?:[._][01])?(?![._\d])",
     "TLS 1.0/1.1"),  # "-TLSv1" turns it off, as Apache's SSLProtocol does
    (CONFIG, r"(?i)\bssl_ecdh_curve\s+(?![^\n;]*MLKEM)[^\n;]*?\b(X25519|X448)\b", None),
    (SSH_CONF, r"(?im)^[ \t]*KexAlgorithms\b(?![^\n]*(?:mlkem|sntrup))", "Classical-only key exchange"),
    (SHELL + CONFIG, r"(?i)\bopenssl\s+genrsa\b|-newkey\s+rsa\b|\bssh-keygen\b[^\n]*-t\s*rsa\b", "RSA"),
    (SHELL, r"(?i)\bssh-keygen\b[^\n]*-t\s*(ed25519|ecdsa|dsa)\b", None),
    # Allowed by NIST, and too small for CNSA 2.0
    (ANY, r"(?i)\baes[-_]?128(?![0-9])", "AES-128"),
    (ANY, r"(?i)\baes[-_]?192(?![0-9])", "AES-192"),
    # Not on an SSH KexAlgorithms line, where curve25519-sha256 is a key exchange, found above
    (ANY, r"(?im)^(?![ \t]*KexAlgorithms\b)[^\n]*?(?:\bsha-?256\b|\bEVP_sha256\b)", "SHA-256"),
    # Already moved
    (ANY, r"(?i)ML[-_]?KEM[-_]?(512|768|1024)", "ML-KEM"),
    (ANY, r"(?i)ML[-_]?DSA[-_]?(44|65|87)", "ML-DSA"),
    (ANY, r"(?i)\bSLH[-_]?DSA", "SLH-DSA"),
    (ANY, r"\b(?:XMSS|HSS/LMS|LMS_SHA256)", "LMS/XMSS"),
    (ANY, r"(?i)\bkyber[-_]?(?:512|768|1024)", "Kyber (before FIPS 203)"),
    (ANY, r"(?i)\bdilithium[-_]?[235]\b", "Dilithium (before FIPS 204)"),
]
RULES = [(where, re.compile(pattern), what) for where, pattern, what in RULES]
PEM = re.compile(r"-----BEGIN ([A-Z0-9 ]+)-----(.*?)-----END \1-----", re.S)
SSH_KEY = re.compile(r"\b(ssh-rsa|ecdsa-sha2-nistp\d+|ssh-ed25519|ssh-dss) AAAA")
SSH_NAMES = {"ssh-rsa": "RSA signature", "ssh-ed25519": "EdDSA", "ssh-dss": "DSA"}
# The object identifier a public key or certificate carries, as DER bytes.
KEY_IDS = [(bytes.fromhex(digits), name) for digits, name in (
    ("0609608648016503040311", "ML-DSA-44"), ("0609608648016503040312", "ML-DSA-65"),
    ("0609608648016503040313", "ML-DSA-87"), ("06092a864886f70d010101", "RSA"), ("06072a8648ce3d0201", "EC"),
    ("06032b6570", "EdDSA"), ("06032b656e", "X25519"))]
RSA_SIZE = re.compile(r"(?<!\d)(1024|2048|3072|4096|8192)(?!\d)")
HASH_COMMENTS = PY + SHELL + RUBY + TF + SSH_CONF + (".toml", ".conf", ".cfg", ".properties")

# Packages that bring weak or early cryptography, each to a name in ALGORITHMS. Looked up in lowercase, with each
# run of "-", "_" and "." as one "-".
DEPENDENCIES = {"pycrypto": "Abandoned library", "node-rsa": "RSA", "x25519-dalek": "X25519",
                "crystals-kyber": "Kyber (before FIPS 203)", "kyber-py": "Kyber (before FIPS 203)"}
PACKAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
STRING = re.compile(r"\"([^\"]*)\"|'([^']*)'")
CARGO_SECTION = re.compile(r"\[(?:[^\]]*\.)?(?:dev-|build-)?dependencies(?:\.([\w-]+))?\]")
GO_VERSION = re.compile(r"(?m)^go[ \t]+1\.(\d+)\b")
GO_HYBRID = "hybrid TLS not Go's default before 1.24"

PROFILES = {"nist": "NIST (IR 8547, October 2026)", "cnsa2": "NSA CNSA 2.0"}
PRIORITY = ("urgent", "high", "medium", "low")
WHY = {
    "urgent": "Weak or exposed today, with no quantum computer needed",
    "high": "May protect secrets: what's captured now can be read once a large quantum computer exists",
    "medium": "Mostly signatures and settings: they have to change before such a computer exists",
    "low": "In tests, or a hash to check",
}


class Unusable(Exception):
    """The scan can't be done. Its message is one line."""


# -- reading ---------------------------------------------------------------

def listed(root):
    """Every file under root worth a look, as posix paths: git's own list where there is one, else a walk."""
    done = None
    if (root / ".git").exists():
        try:
            # The scanned repo's own git settings must not start a program, as a filesystem monitor would.
            done = subprocess.run(["git", "-c", "core.fsmonitor=false", "-C", str(root), "ls-files", "-z", "--cached",
                                   "--others", "--exclude-standard"], capture_output=True, stdin=subprocess.DEVNULL)
        except OSError:
            pass
    if done is not None and done.returncode == 0:
        names = {name for name in done.stdout.decode("utf-8", "surrogateescape").split("\0") if name}
    else:
        names = set()
        for folder, folders, files in os.walk(str(root)):
            folders[:] = [f for f in folders if f not in SKIP_DIRS]
            names.update((Path(folder) / f).relative_to(root).as_posix() for f in files)
    return sorted(name for name in names if not SKIP_DIRS & set(name.split("/")[:-1]))


def text_of(path):
    """A file's text, or None for one it won't read: a link, a binary, or over MAX_BYTES."""
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    return None if b"\0" in data[:8000] else data.decode("utf-8", "replace")


def applies(where, name):
    if where is ANY:
        return True
    base = name.rsplit("/", 1)[-1]
    return any(base.endswith(w) if w.startswith(".") else base.startswith(w) for w in where)


def commented(line, name):
    line = line.lstrip()
    return line.startswith(("//", "/*", "* ", "<!--")) or line.startswith("#") and applies(HASH_COMMENTS, name)


def key_algorithm(body):
    """The algorithm of a public key or certificate, from its DER, or None."""
    try:
        data = base64.b64decode("".join(body.split()), validate=True)
    except (binascii.Error, ValueError):
        return None
    # A certificate names its issuer's signature algorithm too, under other identifiers for RSA and EC.
    found = [(data.find(oid), name) for oid, name in KEY_IDS if oid in data]
    return max(found)[1] if found else None


# -- dependency manifests: each reader gives (line index, package name) for what the file declares, nothing else --

def requirements(lines, text):
    for at, line in enumerate(lines):
        named = PACKAGE.match(line.strip())
        if named:
            yield at, named.group(0)


def pyproject(lines, text):
    """[project] dependencies and [project.optional-dependencies] arrays. Read by lines for where each name is, and
    checked with tomllib where Python has it (3.11 and later)."""
    declared = None
    try:
        import tomllib
    except ImportError:
        tomllib = None
    if tomllib:
        try:
            data = tomllib.loads(text)
        except ValueError:
            return
        project = data.get("project") if isinstance(data.get("project"), dict) else {}
        extras = project.get("optional-dependencies")
        arrays = [project.get("dependencies")] + (list(extras.values()) if isinstance(extras, dict) else [])
        declared = {package(PACKAGE.match(s).group(0)) for array in arrays if isinstance(array, list)
                    for s in array if isinstance(s, str) and PACKAGE.match(s)}
    section, inside = "", False
    for at, line in enumerate(lines):
        code = re.sub(r"(\"[^\"]*\"|'[^']*')|#.*", lambda m: m.group(1) or "", line)
        bare = STRING.sub('""', code).strip()
        if not inside:
            if bare.startswith("["):
                section = bare
                continue
            key = re.match(r"([\w.-]+)\s*=\s*\[", bare)
            if not key or not (key.group(1) == "dependencies" and section == "[project]"
                               or section == "[project.optional-dependencies]"):
                continue
            inside, bare = True, bare[key.end():]
        for first, second in STRING.findall(code):
            named = PACKAGE.match(first or second)
            if named and (declared is None or package(named.group(0)) in declared):
                yield at, named.group(0)
        if "]" in bare:
            inside = False


def package_json(lines, text):
    try:
        data = json.loads(text)
    except ValueError:
        return
    if not isinstance(data, dict):
        return
    for section, names in data.items():
        if not (section == "dependencies" or section.endswith("Dependencies")) or not isinstance(names, dict):
            continue
        start = re.search(r'"{}"\s*:'.format(re.escape(section)), text)
        for name in names:
            where = re.compile(r'"{}"\s*:'.format(re.escape(name))).search(text, start.end() if start else 0)
            yield (text.count("\n", 0, where.start()) if where else 0), name


def cargo(lines, text):
    inside = False
    for at, line in enumerate(lines):
        bare = line.split("#")[0].strip()
        if bare.startswith("["):
            section = CARGO_SECTION.fullmatch(bare)
            inside = bool(section) and not section.group(1)
            if section and section.group(1):
                yield at, section.group(1)
        elif inside:
            named = re.match(r"[\"']?([A-Za-z0-9_-]+)[\"']?\s*=", bare)
            if named:
                yield at, named.group(1)


def go_mod(lines, text):
    """require lines, each by the last part of its module path that isn't a major version."""
    block = False
    for at, line in enumerate(lines):
        bare, path = line.split("//")[0].strip(), None
        if block:
            if bare.startswith(")"):
                block = False
            elif bare:
                path = bare.split()[0]
        elif re.match(r"require\b", bare):
            rest = bare[len("require"):].strip()
            if rest.startswith("("):
                block = True
            elif rest:
                path = rest.split()[0]
        if path:
            parts = [p for p in path.split("/") if not re.fullmatch(r"v\d+", p)]
            yield at, parts[-1] if parts else path


MANIFESTS = {"requirements.txt": requirements, "pyproject.toml": pyproject, "package.json": package_json,
             "Cargo.toml": cargo, "go.mod": go_mod}


def package(name):
    return re.sub(r"[-_.]+", "-", name.lower())


def find(name, text):
    """(findings, how many were ignored) for one file: each {file, line, algorithm, size, source}."""
    lines, found, ignored = text.split("\n"), {}, set()

    def add(offset, algorithm, size=None, source="code", at=None):
        at = text.count("\n", 0, offset) if at is None else at
        if source == "code" and commented(lines[at], name):
            return
        if IGNORE.search(lines[at]):
            ignored.add(at)
        elif (at, algorithm) not in found:
            found[(at, algorithm)] = {"file": name, "line": at + 1, "algorithm": algorithm, "size": size,
                                      "source": source}

    for where, pattern, algorithm in RULES:
        if not applies(where, name):
            continue
        for match in pattern.finditer(text):
            word, what, size = next((g for g in match.groups() if g), None), algorithm, None
            if what is None:
                what = WORDS[re.sub(r"[-_\s]", "", word.lower())]
            elif what in ("ML-KEM", "ML-DSA"):
                what = "{}-{}".format(what, word)
            if what == "RSA":
                near = RSA_SIZE.search(text, match.start(), match.end() + 120)
                size = int(near.group(1)) if near else None
            add(match.start(), what, size)
    for match in PEM.finditer(text):
        label = match.group(1)
        if "PRIVATE KEY" in label:
            add(match.start(), "Private key", source="key file")
        elif label.endswith(("PUBLIC KEY", "CERTIFICATE")):
            what = key_algorithm(match.group(2))
            if what:
                add(match.start(), what, source="certificate" if "CERT" in label else "key file")
    for match in SSH_KEY.finditer(text):
        add(match.start(), SSH_NAMES.get(match.group(1), "ECDSA"), source="key file")
    base = name.rsplit("/", 1)[-1]
    if base in MANIFESTS:
        for at, declared in MANIFESTS[base](lines, text):
            what = DEPENDENCIES.get(package(declared))
            if what:
                add(None, what, source="dependency", at=at)
    if base == "go.mod":
        for match in GO_VERSION.finditer(text):
            if int(match.group(1)) < 24:
                add(match.start(), GO_HYBRID, source="dependency")
    return list(found.values()), len(ignored)


# -- judging ---------------------------------------------------------------

def judge(item, profile):
    """item with its kind, status and priority under a profile. A priority of None means nothing to do."""
    kind, _, status, _ = ALGORITHMS[item["algorithm"]]
    if status == "safe":
        status = "profile" if profile == "cnsa2" and item["algorithm"] in NOT_CNSA2 else "ok"
    if item["algorithm"] == "RSA" and item["size"] and item["size"] < 2048:
        status = "broken"
    in_tests = bool(TESTS.search(item["file"]))
    if status == "ok":
        priority = None
    elif in_tests:
        priority = "low"
    elif status == "exposed" or status == "broken" and kind != "hash":
        priority = "urgent"
    elif status == "quantum" and kind in ("key exchange", "encryption", "key pair"):
        priority = "high"
    elif status == "profile" and kind == "hash":
        priority = "low"
    else:  # signatures, TLS 1.2, drafts, sizes CNSA 2.0 rules out, and hashes that may only be checksums
        priority = "medium"
    return dict(item, kind=kind, status=status, priority=priority, tests=in_tests)


def scan(root, profile="nist"):
    root = Path(root)
    if not root.is_dir():
        raise Unusable("{} isn't a folder".format(root))
    items, read, unread, ignored = [], 0, 0, 0
    for name in listed(root):
        base = name.rsplit("/", 1)[-1]
        prose = Path(base).suffix.lower() in PROSE and base not in MANIFESTS
        if base in SKIP_NAMES or prose or base.endswith(".min.js"):
            continue
        text = text_of(root / name)
        if text is None:
            unread += 1
            continue
        read += 1
        found, skipped = find(name, text)
        items += found
        ignored += skipped
    items = [judge(item, profile) for item in items]
    order = {p: n for n, p in enumerate(PRIORITY)}
    items.sort(key=lambda i: (order.get(i["priority"], 9), i["algorithm"], i["file"], i["line"]))
    return {"profile": profile, "files_read": read, "files_not_read": unread, "ignored": ignored, "findings": items}


# -- writing ---------------------------------------------------------------

def advice(item, profile):
    strict = profile == "cnsa2"
    kem, dsa = ("ML-KEM-1024", "ML-DSA-87") if strict else ("ML-KEM-768", "ML-DSA-65")
    sha = "SHA-384 or SHA-512" if strict else "SHA-256 or better"
    name, kind = item["algorithm"], item["kind"]
    if name == "Private key":
        return "Take it out of the repo and replace the key"
    if kind == "protocol":
        return "TLS 1.3, which post-quantum key exchange needs"
    if kind == "TLS default":
        return "Go 1.24 or later, which offers X25519MLKEM768 by default"
    if kind == "library":
        return "A maintained library, such as cryptography or PyCryptodome"
    if name == "Classical-only key exchange":
        return "mlkem768x25519-sha256 first in KexAlgorithms"
    if kind == "hash":
        return sha + ("" if name == "SHA-256" else ", unless it's only a checksum")
    if kind == "cipher":
        return "AES-256"
    if kind == "key pair":
        return "{} if it protects a key, {} if it signs".format(kem, dsa)
    return dsa if kind == "signature" else kem


def shown(item):
    return "{}-{}".format(item["algorithm"], item["size"]) if item["size"] else item["algorithm"]


def place(item):
    return "`{}:{}`".format(item["file"].replace("|", "\\|").replace("`", "'"), item["line"])


def report(name, result):
    profile, todo = result["profile"], [i for i in result["findings"] if i["priority"]]
    done = [i for i in result["findings"] if not i["priority"] and i["algorithm"].startswith(("ML-", "SLH", "LMS"))]
    counts = Counter(i["priority"] for i in todo)
    out = ["# Quantum readiness scan: {}".format(name), "",
           "Measured against {}. {} files read.".format(PROFILES[profile], result["files_read"]), "",
           "Each row is a pattern match to confirm, not a verdict. This isn't a certificate of compliance, and a clean "
           "scan isn't proof.", "", "| Priority | Places | Why |", "|---|---|---|"]
    out += ["| {} | {} | {} |".format(p, counts[p], WHY[p]) for p in PRIORITY]
    for p in PRIORITY:
        groups = {}
        for i in todo:
            if i["priority"] == p:
                groups.setdefault((shown(i), i["kind"], advice(i, profile)), []).append(place(i))
        if groups:
            out += ["", "## {}".format(p.capitalize()), "", "| Found | Used for | Where | Move to |", "|---|---|---|---|"]
        for (what, kind, move), places in groups.items():
            more = " and {} more".format(len(places) - 8) if len(places) > 8 else ""
            out.append("| {} | {} | {}{} | {} |".format(what, kind, ", ".join(places[:8]), more, move))
    out += ["", "## Already post-quantum", "",
            ", ".join("{} at {}".format(i["algorithm"], place(i)) for i in done[:20]) or "Nothing found.",
            "", "## What this can't see", "",
            "- Cryptography outside this repo: load balancers, CDNs, VPNs, hardware key stores, cloud defaults and other "
            "companies' services.",
            "- What libraries do inside, algorithms chosen at run time, and languages it has no patterns for.",
            "- How long the data must stay secret, which decides what moves first. Ask its owner.",
            "- {} files it didn't read (binary, over 1 MB, or links), and {} lines marked `pqc: ignore`.".format(
                result["files_not_read"], result["ignored"]), "", "## Dates", ""]
    return "\n".join(out + DATES[profile] + [""])


DATES = {
    "nist": [
        "From [NIST IR 8547](https://csrc.nist.gov/pubs/ir/8547/final), October 2026:", "",
        "- RSA, elliptic-curve and Diffie-Hellman cryptography are deprecated after 2030 and disallowed after 2035, at "
        "every key size.",
        "- US federal high value assets and high impact systems move sooner, under OMB M-26-15: key exchange by "
        "December 31, 2030, and signatures by December 31, 2031.",
        "- NIST's standards bind US federal agencies. Others follow them by contract, by regulation or by choice."],
    "cnsa2": [
        "CNSA 2.0 is for US National Security Systems and the products bought for them. New purchases for those systems "
        "must comply from January 1, 2027, unless otherwise noted.", "",
        "Check [NSA's own FAQ](https://media.defense.gov/2022/Sep/07/2003071836/-1/-1/1/CSI_CNSA_2.0_FAQ_.PDF) before "
        "relying on this. NSA's site blocks automated reading, so this profile was written from search extracts of the "
        "FAQ and an NSA author's [draft TLS profile](https://datatracker.ietf.org/doc/draft-becker-cnsa2-tls-profile/)."],
}


def cbom(name, result):
    """The inventory as a CycloneDX 1.6 bill of materials: one component for each algorithm, with where it was seen."""
    groups = {}
    for item in result["findings"]:
        groups.setdefault(shown(item), []).append(item)
    parts = []
    for label, items in sorted(groups.items()):
        algorithm, size = items[0]["algorithm"], items[0]["size"]
        kind, primitive, _, level = ALGORITHMS[algorithm]
        if kind == "protocol":
            crypto = {"assetType": "protocol", "protocolProperties": {"type": "tls", "version": algorithm[4:]}}
        elif kind == "key file":
            crypto = {"assetType": "related-crypto-material",
                      "relatedCryptoMaterialProperties": {"type": "private-key"}}
        else:
            facts, tail = {"primitive": primitive}, re.search(r"-(\d{2,4})$", algorithm)
            if size or tail:
                facts["parameterSetIdentifier"] = str(size or tail.group(1))
            if level is not None:
                facts["nistQuantumSecurityLevel"] = level
            crypto = {"assetType": "algorithm", "algorithmProperties": facts}
        parts.append({"type": "cryptographic-asset", "bom-ref": "crypto/" + label, "name": label,
                      "cryptoProperties": crypto,
                      "evidence": {"occurrences": [{"location": i["file"], "line": i["line"]} for i in items]}})
    return {"bomFormat": "CycloneDX", "specVersion": "1.6", "serialNumber": "urn:uuid:{}".format(uuid.uuid4()),
            "version": 1,
            "metadata": {"timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "component": {"type": "application", "bom-ref": "scanned", "name": name}},
            "components": parts}


# -- the gate --------------------------------------------------------------

def weak(result):
    """How many weak places each file has, by algorithm, tests left out. No line numbers: code above one moves it."""
    found = {}
    for item in result["findings"]:
        if item["priority"] and not item["tests"]:
            found.setdefault(item["file"], Counter())[shown(item)] += 1
    return {name: dict(sorted(counts.items())) for name, counts in sorted(found.items())}


def read_baseline(path):
    """(the profile it was made with, what it accepts)."""
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        profile, accepted = found["profile"], found["accepted"]
        if profile not in PROFILES or not all(type(n) is int for counts in accepted.values() for n in counts.values()):
            raise ValueError
        return profile, accepted
    except FileNotFoundError:
        raise Unusable("{} isn't there. Make it first: {} baseline <folder>".format(path.name, TYPED))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise Unusable("{} can't be read. Make it again: {} baseline <folder>".format(path.name, TYPED))


def gate(root):
    """One line for each weak use the baseline doesn't cover."""
    profile, accepted = read_baseline(Path(root) / BASELINE)
    result, out = scan(root, profile), []
    for name, counts in weak(result).items():
        for what, n in counts.items():
            allowed = accepted.get(name, {}).get(what, 0)
            if n > allowed:
                lines = [str(i["line"]) for i in result["findings"] if i["file"] == name and shown(i) == what]
                out.append("{}: {} {}, {} accepted (line {})".format(name, n, what, allowed, ", ".join(lines)))
    return out


# -- a server's TLS --------------------------------------------------------

TIMEOUT = 15
HOMEBREW = ("/opt/homebrew/opt/openssl@3/bin/openssl", "/usr/local/opt/openssl@3/bin/openssl")
LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
HOSTNAME = re.compile(r"(?=[A-Za-z0-9.-]{{1,253}}$){0}(?:\.{0})*".format(LABEL))
IPV4 = re.compile(r"(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)")
IPV4_LIKE = re.compile(r"[\d.]+")  # all digits and dots, so an address, which IPV4 decides
IPV6 = re.compile(r"\[(?=[^\]]*:)[0-9A-Fa-f:.]{2,45}\]")
TARGET = re.compile(r"(\[[^\]]*\]|[^:\[\]]+)(?::(\d{1,5}))?")
# (what it's called, the groups offered). None leaves the offer to OpenSSL, which from 3.5 puts X25519MLKEM768 first.
HANDSHAKES = (("default", None), ("X25519MLKEM768 only", "X25519MLKEM768"), ("X25519 only", "X25519"))
# OpenSSL names the group it agreed in a line that differs between 3.x releases. The first that's there wins.
GROUPS = [re.compile(r"(?m)^{}:\s*([^,\s]+)".format(line))
          for line in (r"Negotiated (?:TLS1\.3 )?group", r"(?:Server|Peer) Temp Key")]
VERSION = re.compile(r"(?m)^(?:New, |Protocol version: |\s*Protocol\s*:\s*)(TLSv1(?:\.\d)?|SSLv3)\b")


def target(typed):
    """(host, port) from HOST[:PORT], for a hostname, an IPv4 address or a bracketed IPv6 address. Raises Unusable for
    anything else, before anything runs."""
    whole = TARGET.fullmatch(typed or "")
    host, port = (whole.group(1), int(whole.group(2) or 443)) if whole else ("", 0)
    if IPV4_LIKE.fullmatch(host):
        fits = IPV4.fullmatch(host)
    elif host.startswith("["):
        fits = IPV6.fullmatch(host)
    else:
        fits = HOSTNAME.fullmatch(host)  # which starts with a letter or digit, never "-"
    if not fits:
        raise Unusable("{!r} isn't a hostname, an IPv4 address or a bracketed IPv6 address, with :PORT if not 443"
                       .format(typed))
    if not 1 <= port <= 65535:
        raise Unusable("port {} isn't between 1 and 65535".format(port))
    return host, port


def openssl_version(path):
    """(major, minor, what it said) for an OpenSSL, or None for one that won't run or is LibreSSL."""
    try:
        done = subprocess.run([path, "version"], capture_output=True, stdin=subprocess.DEVNULL, timeout=TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None
    said = done.stdout.decode("utf-8", "replace").strip()
    number = re.match(r"OpenSSL (\d+)\.(\d+)", said)
    return (int(number.group(1)), int(number.group(2)), said) if done.returncode == 0 and number else None


def find_openssl():
    """(path, what it said) for an OpenSSL 3.5 or later. $OPENSSL, when set, is the only one tried."""
    chosen = os.environ.get("OPENSSL")
    places = [chosen] if chosen else [shutil.which("openssl")] + list(HOMEBREW)
    for path in places:
        found = openssl_version(path) if path else None
        if found and found[:2] >= (3, 5):
            return path, found[2]
    raise Unusable("this needs OpenSSL 3.5 or later, for ML-KEM, and found none{}. Install it, or set OPENSSL to "
                   "its path".format(" at $OPENSSL" if chosen else " on PATH or from Homebrew"))


def handshake(openssl, host, port, groups):
    """(agreed group, TLS version), each None when OpenSSL didn't say. (None, None) for no handshake."""
    address = "{}:{}".format(host, port)
    command = [openssl, "s_client", "-connect", address]
    if not host.startswith("[") and not IPV4.fullmatch(host):
        command += ["-servername", host]  # a name for SNI: an address is never sent as one
    if groups:
        command += ["-groups", groups]
    try:
        done = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, timeout=TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None, None
    said = (done.stdout + b"\n" + done.stderr).decode("utf-8", "replace")
    group, version = next(filter(None, (g.search(said) for g in GROUPS)), None), VERSION.search(said)
    if done.returncode != 0 or not (group or version):
        return None, None
    return group.group(1) if group else None, version.group(1) if version else None


def tls(typed):
    """(exit code, lines to print) for one server."""
    host, port = target(typed)
    openssl, which = find_openssl()
    address = "{}:{}".format(host, port)
    out, got = ["Using {} ({})".format(which, openssl)], {}
    for name, groups in HANDSHAKES:
        got[name] = handshake(openssl, host, port, groups)
        group, version = got[name]
        out.append("  {:<20} {}".format(name, "{} over {}".format(group or "group not shown", version or "TLS")
                                        if group or version else "no handshake"))
    group = got["default"][0]
    if group and "MLKEM" in group.upper():
        code = 0
        out.append("PASS {} agreed {}, which uses ML-KEM, by default".format(address, group))
    else:
        code = 1
        out.append("FAIL {} {} by default, with no ML-KEM. Traffic recorded now could be read by a large quantum "
                   "computer".format(address, "agreed " + group if group else "gave no group" if got["default"][1]
                                     else "made no handshake"))
    if got["X25519 only"] == (None, None):
        out.append("WARN {} refused a handshake offering only X25519, so a client without ML-KEM may not connect"
                   .format(address))
    return code, out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, about in (("scan", "write the report, the inventory and the findings"),
                        ("baseline", "accept the weak cryptography that's there today"),
                        ("gate", "exit 1 on weak cryptography the baseline doesn't cover")):
        one = sub.add_parser(name, help=about)
        one.add_argument("folder", nargs="?", default=".", help="the repo to read (default: this folder)")
        if name != "gate":
            one.add_argument("--profile", choices=sorted(PROFILES), default="nist")
        if name == "scan":
            one.add_argument("--out", help="where to write, instead of .sanvio/pqc/<name>/ in the factory")
    one = sub.add_parser("tls", help="exit 1 if a server doesn't agree an ML-KEM key exchange (connects to it)")
    one.add_argument("target", metavar="HOST[:PORT]", help="the server to connect to; the port is 443 if left out")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    if args.command == "tls":
        try:
            code, lines = tls(args.target)
        except Unusable as err:
            print("ERROR {}".format(err), file=sys.stderr)
            return 2
        print("\n".join(lines))
        return code
    root = Path(args.folder).resolve()
    try:
        if args.command == "gate":
            new = gate(root)
            print("\n".join("FAIL " + line for line in new) or "PASS no new weak cryptography")
            if new:
                print("Use a post-quantum or hybrid algorithm. Where a person accepts it, put this on the line: "
                      "pqc: ignore <why>")
            return 1 if new else 0
        result = scan(root, args.profile)
        if args.command == "baseline":
            accepted = weak(result)
            (root / BASELINE).write_text(json.dumps({"profile": args.profile, "accepted": accepted}, indent=2) + "\n",
                                         encoding="utf-8")
            print("Accepted {} places in {} files. Commit {} in that repo.".format(
                sum(sum(c.values()) for c in accepted.values()), len(accepted), BASELINE))
            return 0
    except Unusable as err:
        print("ERROR {}".format(err), file=sys.stderr)
        return 2
    name = re.sub(r"[^\w.-]", "-", root.name) or "repo"
    out = Path(args.out) if args.out else ROOT / ".sanvio" / "pqc" / name
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text(report(name, result), encoding="utf-8")
    (out / "cbom.json").write_text(json.dumps(cbom(name, result), indent=2) + "\n", encoding="utf-8")
    (out / "findings.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    counts = Counter(i["priority"] for i in result["findings"] if i["priority"])
    print("{} files read: {}.\nReport: {}".format(
        result["files_read"], ", ".join("{} {}".format(counts[p], p) for p in PRIORITY), out / "report.md"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
