"""Private, size-limited professional document storage and scan gating."""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
import shutil
import subprocess
import uuid

MAX_DOCUMENT_BYTES = 8 * 1024 * 1024
ALLOWED_SIGNATURES = {
    "application/pdf": lambda data: data.startswith(b"%PDF-"),
    "image/png": lambda data: data.startswith(b"\x89PNG\r\n\x1a\n"),
    "image/jpeg": lambda data: data.startswith(b"\xff\xd8\xff"),
}


def detect_media_type(data: bytes) -> str | None:
    for media_type, matches in ALLOWED_SIGNATURES.items():
        if matches(data):
            return media_type
    return None


def scan_private_file(path: Path) -> str:
    scanner = shutil.which("clamdscan") or shutil.which("clamscan")
    if not scanner:
        return "quarantined"
    command = [scanner, "--no-summary"]
    if Path(scanner).name == "clamdscan":
        # Documents live in a private directory that the daemon user cannot
        # traverse. FILDES/--fdpass fails for this API-created path on this
        # host, while INSTREAM sends bytes through clamd's local socket and
        # keeps the private storage path inaccessible to the daemon.
        command.append("--stream")
    else:
        command.extend(["--max-filesize=9M", "--max-scansize=16M", "--max-recursion=8"])
    command.append(str(path))
    try:
        result = subprocess.run(
            command, check=False, capture_output=True, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "quarantined"
    if result.returncode == 0:
        return "clean"
    if result.returncode == 1:
        return "rejected"
    return "quarantined"


def store_private_document(data: bytes, *, storage_root: str | Path,
                           scanner=scan_private_file) -> dict[str, str | int]:
    if not data or len(data) > MAX_DOCUMENT_BYTES:
        raise ValueError("Document size is invalid")
    media_type = detect_media_type(data)
    if media_type is None:
        raise ValueError("Document type is not allowed")
    root = Path(storage_root)
    if root.is_symlink():
        raise ValueError("Private document storage is unavailable")
    if not root.exists():
        root.mkdir(parents=True, mode=0o700, exist_ok=False)
    if not root.is_dir() or (root.stat().st_mode & 0o077):
        raise ValueError("Private document storage permissions are unsafe")
    object_key = uuid.uuid4().hex
    path = root / object_key
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        scan_status = scanner(path)
        if scan_status not in {"clean", "rejected", "quarantined"}:
            scan_status = "quarantined"
        return {
            "object_key": object_key,
            "sha256": hashlib.sha256(data).hexdigest(),
            "media_type": media_type,
            "size_bytes": len(data),
            "scan_status": scan_status,
        }
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def remove_private_document(storage_root: str | Path, object_key: str) -> None:
    if not re.fullmatch(r"[a-f0-9]{32}", object_key):
        return
    root = Path(storage_root)
    try:
        resolved_root = root.resolve(strict=True)
        candidate = resolved_root / object_key
        if candidate.is_symlink():
            return
        path = candidate.resolve(strict=False)
        if path == candidate and path.parent == resolved_root:
            path.unlink(missing_ok=True)
    except OSError:
        return
