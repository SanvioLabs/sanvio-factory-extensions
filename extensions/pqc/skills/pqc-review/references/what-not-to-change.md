# What not to change

Adapted from [DrCintas/quantum-safe](https://github.com/DrCintas/quantum-safe)
(MIT), rewritten for this skill. Its notice is at the end.

Read this before drafting any ticket. A post-quantum move done badly breaks
things that were fine, or swaps a known weakness for an unknown one.

## Leave these alone

- **AES-256, SHA-384, SHA-512 and HMAC.** A quantum computer doesn't break
  them. AES-128 and SHA-256 are fine under NIST, and only CNSA 2.0 asks for the
  larger sizes.
- **A hash that's only a checksum or a cache key.** MD5 or SHA-1 there isn't a
  security finding. Say so in the review, and suggest `pqc: ignore <why>` on
  the line rather than a rewrite.
- **The classical half of a hybrid.** `X25519MLKEM768` keeps X25519 so a flaw
  in ML-KEM doesn't undo the exchange. Don't propose pure ML-KEM in its place
  unless the standard the person chose asks for it, and under CNSA 2.0 ask
  first.
- **The classical fallback.** Don't take `X25519` out of a server's groups.
  Clients without ML-KEM would stop connecting.
- **Short-lived signatures, before key exchange.** Login tokens move after
  the traffic that can be recorded today.

## Don't do these

- **Write cryptography.** No hand-built hybrids, no primitives wired together
  in application code. A move is to a maintained library's standard algorithm.
- **Change a format without a way back.** Data encrypted or signed under the
  old algorithm must still open or verify. Accept both, write the new one, and
  retire the old one in a later ticket.
- **Upgrade a library across a major version and change an algorithm in the
  same ticket.** Two changes make one failure hard to read.
- **Pin a draft.** Kyber and Dilithium from before FIPS 203 and 204 don't
  interoperate with ML-KEM and ML-DSA. A move from a draft goes to the
  standard, not to a newer draft.
- **Touch a key.** The review never prints, moves or rotates a key. A key in
  the repo gets a ticket that says to replace it, and a person does that.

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
