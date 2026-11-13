"""Verify every release payload member before an activation attempt."""
from __future__ import annotations
import argparse
import hashlib
import json
import sys
from pathlib import Path
from bootstrap_offline import OfflineBootstrapError, verify

def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("release", type=Path)
    release = parser.parse_args().release.resolve()
    try:
        manifest = json.loads((release / "release-manifest.json").read_text(encoding="utf-8"))
        if manifest.get("schema_version") != 2 or not isinstance(manifest.get("files"), list):
            raise ValueError("release_manifest_schema")
        expected = set()
        for record in manifest["files"]:
            path = record["path"]
            if not isinstance(path, str) or Path(path).is_absolute() or ".." in Path(path).parts:
                raise ValueError("release_manifest_path")
            member = release / path
            if not member.is_file() or member.is_symlink() or member.stat().st_size != record["size"] or digest(member) != record["sha256"]:
                raise ValueError(f"release_member_invalid:{path}")
            expected.add(path)
        actual = {path.relative_to(release).as_posix() for path in release.rglob("*") if path.is_file() and path.name != "release-manifest.json"}
        if actual != expected:
            raise ValueError("release_unexpected_member")
        verify(release / "vendor" / "wheels")
    except (OSError, ValueError, KeyError, TypeError, OfflineBootstrapError) as exc:
        print(f"RELEASE_VERIFICATION_FAILED={exc}", file=sys.stderr)
        return 2
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
