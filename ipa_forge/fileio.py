# SPDX-License-Identifier: GPL-3.0-or-later
"""Small shared helpers for safe file writes.

All writes go to a unique temp file in the destination directory and publish
via os.replace(), preserving an existing file's permission bits by default.
"""

from __future__ import annotations

import hashlib
import os
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path


def atomic_write_bytes(
    path: Path,
    data: bytes,
    *,
    mode: int | None = None,
    default_mode: int = 0o644,
    create_parents: bool = True,
    validate: Callable[[Path], object] | None = None,
) -> None:
    """Atomically replace `path` with `data`.

    Preserves the existing file's mode when present and no explicit mode is
    passed. `validate` runs against the fully written temp file before the
    atomic replace, so callers can reject invalid output without touching the
    destination.
    """
    if create_parents:
        path.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        try:
            mode = stat.S_IMODE(path.stat().st_mode)
        except OSError:
            mode = default_mode
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
        os.chmod(tmp_path, mode)
        if validate is not None:
            validate(tmp_path)
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)


def atomic_write_text(
    path: Path,
    text: str,
    *,
    encoding: str = "utf-8",
    mode: int | None = None,
    default_mode: int = 0o644,
    create_parents: bool = True,
    validate: Callable[[Path], object] | None = None,
) -> None:
    atomic_write_bytes(
        path,
        text.encode(encoding),
        mode=mode,
        default_mode=default_mode,
        create_parents=create_parents,
        validate=validate,
    )


def sha256_of(path: Path, *, chunk_size: int = 1 << 20) -> str:
    """Streaming SHA-256 of a file."""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(chunk_size), b""):
                h.update(chunk)
    except OSError as e:
        raise OSError(f"cannot hash '{path}': {e}") from e
    return h.hexdigest()
