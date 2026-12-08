# Product C09 local HTTPS proxy

The sandbox candidate uses the exact origin `https://127.0.0.1:19525`. This
keeps staging's HTTPS-origin and Secure-cookie requirements enabled. The
standard-library runner in `ops/run_product_c09_local_proxy.py` binds only to
`127.0.0.1:19525`, sends `/api` and `/api/*` to `127.0.0.1:19527`, and sends
other paths to `127.0.0.1:19526`. It refuses non-loopback configuration and
upstream redirects away from the HTTPS loopback origin. It does not configure
a public listener or route.

For a local-only self-signed certificate, create a private directory and a
throwaway certificate whose subject alternative name is the loopback IP:

```sh
umask 077
mkdir -p "$HOME/.local/share/conecta-c09-tls"
openssl req -x509 -newkey rsa:2048 -nodes -days 30 \
  -keyout "$HOME/.local/share/conecta-c09-tls/loopback.key" \
  -out "$HOME/.local/share/conecta-c09-tls/loopback.crt" \
  -subj '/CN=127.0.0.1' -addext 'subjectAltName=IP:127.0.0.1'
```

Run the proxy on the isolated host with explicit paths:

```sh
python3 ops/run_product_c09_local_proxy.py \
  --cert "$HOME/.local/share/conecta-c09-tls/loopback.crt" \
  --key "$HOME/.local/share/conecta-c09-tls/loopback.key"
```

To use it from a workstation, tunnel only the loopback proxy port over SSH:

```sh
ssh -N -L 19525:127.0.0.1:19525 user@isolated-host
```

Then open `https://127.0.0.1:19525` locally and explicitly trust the temporary
self-signed certificate in that local browser session if prompted. Do not
install this certificate on a public virtual host, expose port 19525 through a
firewall, or use a public-domain certificate/key for the sandbox.

The C09 transaction remains disabled until the host's effective systemd
configuration, listener isolation, TLS runner setup, service restoration, and
rollback behavior have independent host proof. This document and runner do not
change active C09 configuration or publish a route.
