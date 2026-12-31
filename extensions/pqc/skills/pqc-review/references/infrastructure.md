# Moving key exchange where TLS ends

Adapted from [DrCintas/quantum-safe](https://github.com/DrCintas/quantum-safe)
(MIT), rewritten for this skill. Its notice is at the end.

Read this when a ticket moves TLS at a web server, a proxy or a cloud load
balancer. For many services this is the only place key exchange happens, and
the scan sees it only when its config is in the repo.

Every move here is the same shape: offer `X25519MLKEM768` first, keep `X25519`
after it for older clients, and make sure TLS 1.3 is on, which the hybrid
needs. Then check from outside with `./factory pqc tls <host>`. A `WARN` there
means the classical fallback is gone.

Each directive below links to the vendor's own page. A server built on an
OpenSSL older than 3.5 doesn't know the hybrid's name, whatever its config says.

## nginx

- [`ssl_ecdh_curve`](https://nginx.org/en/docs/http/ngx_http_ssl_module.html#ssl_ecdh_curve)
  lists the groups. Left unset, it's `auto`, which takes OpenSSL's default
  offer.
- If it's set: `ssl_ecdh_curve X25519MLKEM768:X25519:prime256v1;`
- [`ssl_protocols`](https://nginx.org/en/docs/http/ngx_http_ssl_module.html#ssl_protocols)
  must include `TLSv1.3`.
- `nginx -V` shows the OpenSSL it was built with.

## Apache httpd

- Groups are passed to OpenSSL with
  [`SSLOpenSSLConfCmd`](https://httpd.apache.org/docs/2.4/mod/mod_ssl.html#sslopensslconfcmd):
  `SSLOpenSSLConfCmd Curves X25519MLKEM768:X25519:prime256v1`
- [`SSLProtocol`](https://httpd.apache.org/docs/2.4/mod/mod_ssl.html#sslprotocol)
  must allow `TLSv1.3`.

## HAProxy

- `curves` on a `bind` line, or `ssl-default-bind-curves` in `global`, lists
  the groups ([HAProxy configuration manual](https://docs.haproxy.org/)). Put
  `X25519MLKEM768` first.
- `haproxy -vv` shows the TLS library it was built with.

## Envoy

- `ecdh_curves` in the listener's `tls_params` lists the groups
  ([Envoy TLS parameters](https://www.envoyproxy.io/docs/envoy/latest/api-v3/extensions/transport_sockets/tls/v3/common.proto)).
  Check that page, for the Envoy version you run, lists `X25519MLKEM768`
  before a ticket sets it.

## Cloud load balancers

The provider chooses the TLS library. The move is to pick a policy that offers
ML-KEM, never to configure groups by hand. Each provider says which policies
do on its own page:

- **AWS:** [Elastic Load Balancing security policies](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/describe-ssl-policies.html)
- **Google Cloud:** [SSL policies](https://cloud.google.com/load-balancing/docs/ssl-policies-concepts)
- **Azure:** [Application Gateway TLS policy](https://learn.microsoft.com/azure/application-gateway/application-gateway-ssl-policy-overview)
- **Cloudflare:** [post-quantum cryptography](https://developers.cloudflare.com/ssl/post-quantum-cryptography/)

Where the policy is set in Terraform or similar in the repo, the ticket changes
that line. Where it's set in a console, the ticket is for whoever owns the
account, and says which policy to choose.

Two connections are worth asking about: the client to the load balancer, and
the load balancer to the service behind it. A policy often covers only the
first.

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
