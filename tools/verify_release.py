"""Verify both offline demo and current product release manifests."""
from __future__ import annotations
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
try:
    from .bootstrap_offline import OfflineBootstrapError, verify
except ImportError:  # Script execution from the release tools directory.
    from bootstrap_offline import OfflineBootstrapError, verify

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")


def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _manifest_files(manifest: object, release: Path) -> set[str]:
    if not isinstance(manifest, dict) or manifest.get("schema_version") not in {1, 2, 3}:
        raise ValueError("release_manifest_schema")
    if manifest["schema_version"] == 3 and not (
        manifest.get("product") == "vivaion-conecta"
        and isinstance(manifest.get("source_commit"), str)
        and _COMMIT.fullmatch(manifest["source_commit"])
        and manifest.get("files_sha256") == "sha256"
    ):
        raise ValueError("release_manifest_provenance")
    records = manifest.get("files")
    if not isinstance(records, list) or not records:
        raise ValueError("release_manifest_schema")

    expected: set[str] = set()
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("release_manifest_record")
        relative = record.get("path")
        sha256 = record.get("sha256")
        if (not isinstance(relative, str) or not relative or Path(relative).is_absolute()
                or ".." in Path(relative).parts or "\\" in relative
                or relative == "release-manifest.json" or relative in expected):
            raise ValueError("release_manifest_path")
        if not isinstance(sha256, str) or not _SHA256.fullmatch(sha256):
            raise ValueError("release_manifest_digest")
        member = release / relative
        cursor = release
        for part in Path(relative).parts:
            cursor = cursor / part
            if cursor.is_symlink():
                raise ValueError("release_member_symlink")
        if not member.is_file() or not member.resolve().is_relative_to(release.resolve()):
            raise ValueError("release_member_invalid")
        if manifest["schema_version"] in {2, 3}:
            size = record.get("size")
            if isinstance(size, bool) or not isinstance(size, int) or size < 0 or member.stat().st_size != size:
                raise ValueError("release_member_size")
        elif "size" in record and record["size"] != member.stat().st_size:
            raise ValueError("release_member_size")
        if digest(member) != sha256:
            raise ValueError("release_member_digest")
        expected.add(relative)
    return expected


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("release", type=Path)
    release = parser.parse_args().release.resolve()
    try:
        manifest = json.loads((release / "release-manifest.json").read_text(encoding="utf-8"))
        expected = _manifest_files(manifest, release)
        actual = set()
        for path in release.rglob("*"):
            relative = path.relative_to(release)
            if (not path.is_file() or path.name == "release-manifest.json"
                    or path.suffix == ".pyc" or "__pycache__" in relative.parts):
                continue
            actual.add(relative.as_posix())
        if actual != expected:
            raise ValueError("release_unexpected_member")
        verify(release / "vendor" / "wheels")
    except (OSError, ValueError, KeyError, TypeError, OfflineBootstrapError) as exc:
        print(f"RELEASE_VERIFICATION_FAILED={exc}", file=sys.stderr)
        return 2
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
