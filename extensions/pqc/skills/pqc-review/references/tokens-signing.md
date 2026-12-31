# Moving tokens and signatures

Adapted from [DrCintas/quantum-safe](https://github.com/DrCintas/quantum-safe)
(MIT), rewritten for this skill. Its notice is at the end.

Read this when a ticket moves a signature: login tokens, signed releases,
firmware, documents or certificates. A signature is attacked when it's
checked, not when it's made. So what matters is how long it must hold, not how
secret the data is.

## How long it must hold decides the order

- **Minutes to days**, such as a session token or a signed URL. A forger would
  need a quantum computer while the token is still valid. These move last.
- **Years**, such as firmware, a signed release, a contract or a root
  certificate. Something signed today must still be trusted then. These move
  first among signatures.

## Login tokens (JWT, JOSE, COSE)

- `RS256`, `PS256`, `ES256` and `EdDSA` are all classical signatures.
- The post-quantum algorithms for JOSE and COSE are still IETF drafts
  ([ML-DSA for JOSE and COSE](https://datatracker.ietf.org/doc/draft-ietf-cose-dilithium/)).
  Don't ticket a move to one until the token library supports it.
- The ticket worth opening now puts the algorithm in one place: one allow-list
  the verifier checks `alg` against, and keys published by key ID, as a JWKS
  does. Then a later change of algorithm is a setting, and old and new tokens
  can be accepted side by side while the old ones expire.
- A verifier that takes `alg` from the token without an allow-list is a
  problem today, with no quantum computer needed. Rank it urgent.

## Releases, firmware and documents

- The standards are ML-DSA ([FIPS 204](https://csrc.nist.gov/pubs/fips/204/final))
  and SLH-DSA ([FIPS 205](https://csrc.nist.gov/pubs/fips/205/final)). For
  firmware, LMS and XMSS ([SP 800-208](https://csrc.nist.gov/pubs/sp/800/208/final))
  are already approved, and CNSA 2.0 names them for it.
- LMS and XMSS keep state: each private key signs a fixed number of times, and
  reusing a state breaks it. A ticket that proposes them says who keeps that
  state, and where.
- During the move, sign with both the old and the new algorithm, so verifiers
  that haven't upgraded still accept the release.

## Certificates

- The certificate authority decides what it can issue. Ask it whether it
  issues ML-DSA certificates, and for which uses, before a ticket depends on
  one.
- A certificate's signature is a signature like any other. A short-lived leaf
  certificate moves after the long-lived root and intermediates that vouch
  for it.

---

The notice for the work this note adapts:

Copyright (c) 2026 dr_cintas

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
