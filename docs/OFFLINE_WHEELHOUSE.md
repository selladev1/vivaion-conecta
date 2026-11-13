# Offline Python wheelhouse

`vendor/wheels/` is the only permitted Python dependency source for an offline
Conecta release. The committed placeholder has no wheels and is intentionally
rejected by `tools/bootstrap_offline.py`.

A trusted acquisition environment must download wheels for **CPython 3.12 on
Linux x86_64**, including FastAPI, Uvicorn, Pytest and every transitive
dependency. Before committing them, generate `manifest.json` with each wheel's
filename, normalized package name, version, byte size and SHA-256. Generate
`requirements-offline.txt` with every package pinned and a matching
`--hash=sha256:...` entry.

The release bootstrap verifies the manifest, rejects missing, extra, symlinked,
tampered or incompatible wheels, creates a project-local temporary virtual
environment and invokes pip only as:

```
pip install --no-index --no-deps --require-hashes --find-links vendor/wheels -r vendor/wheels/requirements-offline.txt
```

No network index, global site-packages or arbitrary install directory is used.
Real wheel acquisition and its review are external to the isolated MCP job.
