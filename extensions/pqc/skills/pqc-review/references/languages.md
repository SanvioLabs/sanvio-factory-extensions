# Moving key exchange, by language

Adapted from [DrCintas/quantum-safe](https://github.com/DrCintas/quantum-safe)
(MIT), rewritten for this skill. Its notice is at the end.

Read this when a ticket moves TLS or key exchange in application code. In most
languages the hybrid `X25519MLKEM768` comes from the TLS library, not from code
you write. The ticket is usually to upgrade that library, or to stop code from
overriding its default offer.

Each version below links to the vendor's own page. Check that page before a
ticket names a version.

## First, find who chooses

- **The library's default.** Nothing to change in code. Upgrade the library,
  then check with `./factory pqc tls <host>`.
- **A setting that lists groups or curves.** A hard-coded list overrides the
  default and often leaves the hybrid out. Add `X25519MLKEM768` first and keep
  `X25519` after it, so older clients still connect.
- **Something in front.** A load balancer or proxy ends TLS. See
  [`infrastructure.md`](infrastructure.md).

## Go

- `crypto/tls` offers `X25519MLKEM768` by default from Go 1.24
  ([release notes](https://go.dev/doc/go1.24)). A `go.mod` with an older `go`
  line is what the scan flags.
- If `tls.Config.CurvePreferences` is set, it replaces the default. Add
  `tls.X25519MLKEM768` to it, or remove the setting.
- Go 1.24 also added `crypto/mlkem` for ML-KEM outside TLS. Use it only when
  the code already does its own key exchange, and through a ticket that says
  why TLS won't do.

## Python

- The `ssl` module uses the OpenSSL Python was built with:
  `python3 -c "import ssl; print(ssl.OPENSSL_VERSION)"`. OpenSSL 3.5 offers
  `X25519MLKEM768` by default
  ([OpenSSL 3.5 notes](https://openssl-library.org/news/openssl-3.5-notes/)).
- So the move is usually a Python or base image built on OpenSSL 3.5 or later,
  not a code change.
- Code that calls `set_ecdh_curve` or passes its own groups narrows the offer.
  Find it and take it out, or add the hybrid.

## Node.js

- Node's `tls` uses the OpenSSL bundled with it: check
  `node -p process.versions.openssl`. From 3.5 the default offer includes the
  hybrid.
- The `ecdhCurve` option of `tls.createSecureContext` and `https` servers
  replaces the default ([Node `tls` docs](https://nodejs.org/api/tls.html)).
  If it's set, add `X25519MLKEM768` to it.

## Java

- The JDK has ML-KEM from JDK 24
  ([JEP 496](https://openjdk.org/jeps/496)), and ML-DSA from the same release
  ([JEP 497](https://openjdk.org/jeps/497)).
- Those JEPs are the algorithms, not hybrid TLS. For TLS, check the JDK
  release notes for the version you run, or terminate TLS in front of the
  service. Bouncy Castle's JSSE provider is another route
  ([Bouncy Castle](https://www.bouncycastle.org/)). Check its release notes for
  the hybrid groups it supports before a ticket depends on them.

## .NET

- .NET 10 added `MLKem`, `MLDsa` and `SlhDsa` in
  `System.Security.Cryptography`
  ([what's new in .NET 10](https://learn.microsoft.com/dotnet/core/whats-new/dotnet-10/libraries)).
- `SslStream` uses the operating system's TLS: SChannel on Windows, OpenSSL on
  Linux. Hybrid TLS comes from the OS, so on Linux the move is OpenSSL 3.5 or
  later in the image.

## Rust

- `rustls` can offer `X25519MLKEM768`. Check the
  [rustls releases](https://github.com/rustls/rustls/releases) for the version
  that made it the default with the crypto provider you use.
- Code that sets `kx_groups` on a provider narrows the offer. Add the hybrid.
- The `openssl` crate, and `native-tls` on Linux, follow the system's OpenSSL.

## Anything else

Ruby, PHP, C and C++ programs linked to OpenSSL get the hybrid from OpenSSL
3.5 or later, unless their code or settings name the groups. For anything
else, find which TLS library ends the connection and read its documentation.
Then check the running server with `./factory pqc tls <host>`.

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
