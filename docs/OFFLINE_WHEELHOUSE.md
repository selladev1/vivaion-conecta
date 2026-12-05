# Offline Python wheelhouse

`vendor/wheels/` is the only Python dependency source accepted by the Conecta release builder. It contains the pinned CPython 3.12/Linux x86_64 wheels, a SHA-256 manifest, and a hash-locked `requirements-offline.txt` for the runtime and development dependencies.

`tools/bootstrap_offline.py --verify-only` validates every wheel's filename compatibility, size, SHA-256 and exact wheelhouse contents. `tools/build_release.py` additionally verifies the pinned SHA-256 of `requirements.lock` and confirms that every locked runtime package/version appears in the offline requirements. A missing dependency, version mismatch, extra wheel, or digest change fails the release build.

To build the runtime environment without network access:

```sh
python tools/bootstrap_offline.py --target .wheel-env --wheelhouse vendor/wheels -- -m uvicorn app.main:app
```

When changing `requirements.lock` or `requirements-dev.txt`, acquire wheels for CPython 3.12/Linux x86_64, verify their origin, then regenerate `manifest.json` and `requirements-offline.txt` with each exact version and wheel hash. Update the pinned lock digest in `tools/build_release.py` and run the offline bootstrap tests plus a clean offline install before building a release. Never put credentials or private index URLs in the wheelhouse manifest.
