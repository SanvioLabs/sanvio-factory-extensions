# Post-quantum review

The `pqc` extension finds the cryptography in a repo, says what a large quantum
computer would break, and helps you plan the move. A script takes the
inventory, a skill turns it into a review with draft tickets, and a gate stops
new weak cryptography from going in.

It gives you evidence for a compliance conversation. It doesn't certify
anything.

## Run a review

Ask your agent for a "post-quantum review of projects/app". The
[`pqc-review`](../skills/pqc-review/SKILL.md) skill runs the scan, reads the
code behind each finding, asks how long your data must stay secret, and drafts
tickets for you to choose from.

Or run only the scan:

```bash
./factory pqc scan projects/app
./factory pqc scan projects/app --profile cnsa2
```

In a factory from before 2027.01, type `python3 scripts/pqc.py` in place of
`./factory pqc`.

It writes three files to `.sanvio/pqc/app/`, which git ignores:

| File | For |
|---|---|
| `report.md` | You: what was found, where, and what to move to |
| `cbom.json` | Other tools: a CycloneDX 1.6 inventory, often called a CBOM |
| `findings.json` | The skill |

Treat all three as sensitive. They list your weak points.

Besides code and config, the scan reads `requirements.txt`, `pyproject.toml`,
`package.json`, `Cargo.toml` and `go.mod` against a fixed list of packages that
bring weak or early cryptography, and SSH key exchange in `sshd_config` and
`ssh_config`.

## What the priorities mean

| Priority | Means |
|---|---|
| urgent | Weak or exposed today: a private key in the repo, DES, TLS 1.0, RSA under 2048 bits |
| high | RSA encryption, Diffie-Hellman, elliptic-curve key exchange, and key pairs that may be used for either. Traffic recorded now can be opened later |
| medium | Signatures, TLS 1.2, MD5 and SHA-1, and early versions of the new algorithms |
| low | Anything in tests, and SHA-256 under CNSA 2.0 |

AES-128 and SHA-256 are fine under NIST. CNSA 2.0 asks for AES-256 and SHA-384
or larger.

## Stop new weak cryptography

```bash
./factory pqc baseline projects/app   # accept what's there today
./factory pqc gate projects/app       # exit 1 on anything new
```

Commit the `pqc-baseline.json` it writes in that repo, then run the gate in
that repo's CI. It counts uses in each file, so moving code around doesn't trip
it, and it leaves tests alone. The baseline names your weak points too, so
think before committing one to a public repo.

To accept one line, say why on that line: `# pqc: ignore checksum only`.

## Check a server's TLS

The scan reads files. To see what a running server agrees, ask it:

```bash
./factory pqc tls example.com
./factory pqc tls example.com:8443
```

It makes three handshakes with OpenSSL: one with OpenSSL's own default offer,
one offering only the hybrid `X25519MLKEM768`, and one offering only the
classical `X25519`. For each it prints the group the server agreed and the TLS
version.

| It prints | Exit | Means |
|---|---|---|
| `PASS` | 0 | The default handshake agreed a group that uses ML-KEM |
| `FAIL` | 1 | It agreed something else, named on the line, or no handshake was made. A timeout after 15 seconds counts as none |
| `WARN` | unchanged | The server refused `X25519` on its own, so clients without ML-KEM may not connect |
| `ERROR` | 2 | No OpenSSL 3.5 or later was found, or what you typed isn't a hostname, an IPv4 address or a bracketed IPv6 address such as `[::1]:443` |

It needs OpenSSL 3.5 or later, the first release with ML-KEM. It tries
`$OPENSSL` first, and only that when it's set, then the `openssl` on your
`PATH`, then Homebrew's `openssl@3`. macOS ships LibreSSL as `openssl`, which
won't do: `brew install openssl@3`.

`tls` is the only command here that opens a connection, and only to the host you
typed. It checks key exchange only: not the certificate, its signature, or SSH.
A `PASS` is for that one address, from where you ran it. A load balancer or CDN
in front of other servers may answer differently elsewhere.

## What it can't see

The scan, which reads only the repo, can't see:

- **Outside the repo:** where TLS ends, your certificates, VPNs, hardware key
  stores, cloud defaults, and other companies' services. For many teams that's
  most of it. `pqc tls` checks the first of these, one server at a time.
- **Inside libraries** that aren't on that list, lock files, and algorithms
  chosen at run time.
- **Languages without patterns.** It has them for Python, JavaScript,
  TypeScript, Java, Kotlin, Scala, Go, .NET, C, C++, Rust, Ruby, PHP, Terraform,
  shell and common config files. In others it finds only keys, token
  algorithms and names such as AES-128.

It matches patterns, so it's sometimes wrong. The skill's job is to check.

## The standards

- **NIST** is the default, from [IR 8547](https://csrc.nist.gov/pubs/ir/8547/final),
  October 2026. RSA, elliptic-curve and Diffie-Hellman cryptography are
  deprecated after 2030 and disallowed after 2035. The most sensitive US
  federal systems move sooner. NIST suggests ML-KEM-768 as the default for key
  exchange; ML-DSA-65 for signatures is this extension's choice.
- **CNSA 2.0** is NSA's stricter set, for US National Security Systems and the
  products bought for them. New purchases must comply from January 1, 2027,
  unless otherwise noted.
- **NSA advisory PP-26-4956**, December 2, 2026, listed on NSA's
  [cybersecurity advisories index](https://www.nsa.gov/Cybersecurity/Cybersecurity-Advisories-Guidance/).
  Under it, the `pqc-review` skill ranks 256-bit elliptic curves (X25519,
  P-256, Ed25519, secp256k1) that protect long-lived data above P-384. The
  scan's priorities don't change.

**Check CNSA 2.0 and the advisory with NSA before you rely on them.** NSA's site
blocks automated reading, so that profile was written from search extracts of
its [FAQ](https://media.defense.gov/2022/Sep/07/2003071836/-1/-1/1/CSI_CNSA_2.0_FAQ_.PDF)
and an NSA author's
[draft TLS profile](https://datatracker.ietf.org/doc/draft-becker-cnsa2-tls-profile/).

## Credits

`pqc tls` and the `pqc-review` skill's reference notes (languages,
infrastructure, tokens and signing, and what not to change) are adapted from
[DrCintas/quantum-safe](https://github.com/DrCintas/quantum-safe), MIT
licensed, Copyright (c) 2026 dr_cintas. The approach and the topics come from
there. The code and the wording are this extension's, and each note carries
the MIT notice.
