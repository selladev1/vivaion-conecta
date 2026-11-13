"""Bind a completed Svelte build to the exact Git commit being released."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
expected = sys.argv[1] if len(sys.argv) == 2 else ""
actual = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
if not expected or expected != actual:
    raise SystemExit("frontend build stamp must match current HEAD")
build = root / "web" / "build"
entry = build / "index.js"
required = [entry, build / "adapter-node.js", build / "server" / "server.js"]
if any(not path.is_file() or path.stat().st_size == 0 for path in required):
    raise SystemExit("incomplete compiled SvelteKit adapter-node build")
digest = hashlib.sha256(entry.read_bytes()).hexdigest()
(build / "deployment-stamp.json").write_text(json.dumps({"source_commit": actual, "entry_sha256": digest}, sort_keys=True) + "\n")
print("frontend build stamped for " + actual)
