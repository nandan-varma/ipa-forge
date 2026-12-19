# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared content-addressed disk cache helpers.

Parsing the Objective-C class table or IL2CPP metadata of a real app binary
costs seconds; repeated commands against the same unchanged binary reuse a
cached analysis keyed by content hash. All namespaces share location,
atomic-write, eviction, and corruption-handling behavior.
"""

from __future__ import annotations

import contextlib
import os
import pickle
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ipa_forge.fileio import sha256_of

if TYPE_CHECKING:
    from ipa_forge.machO.objc import MachOAnalysis

_FORMAT_VERSION = 1
"""Bump when MachOAnalysis or any dataclass it holds changes shape."""

_MAX_ENTRIES = 16
"""Entries are large (tens of MB for a big app). Cap the directory and evict
the least recently used, so iterating over many app versions cannot grow the
cache without bound."""

_SAFE_BUILTINS = {"set", "frozenset", "slice", "dict", "list", "tuple", "str", "bytes", "int", "float", "bool"}


class _RestrictedUnpickler(pickle.Unpickler):
    """Only allow this package's own dataclasses and plain built-in containers.

    Cache entries are local files but may live under an overridable cache
    directory; refusing arbitrary import paths prevents cache poisoning from
    becoming code execution.
    """

    def find_class(self, module: str, name: str) -> Any:
        if module.startswith("ipa_forge.") or (module == "builtins" and name in _SAFE_BUILTINS):
            return super().find_class(module, name)
        raise pickle.UnpicklingError(f"cache entry references disallowed global {module}.{name}")


def disabled() -> bool:
    """True when ``FORGE_NO_CACHE`` is set to anything non-empty."""
    return bool(os.environ.get("FORGE_NO_CACHE"))


def cache_dir() -> Path:
    """Cache location: ``$FORGE_CACHE_DIR``, else ``$XDG_CACHE_HOME/ipa-forge``,
    else ``~/.cache/ipa-forge``."""
    override = os.environ.get("FORGE_CACHE_DIR")
    if override:
        return Path(override)
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "ipa-forge"


def digest_file(path: Path) -> str:
    return sha256_of(path)


def entry_path(namespace: str, version: int, digest: str) -> Path:
    return cache_dir() / namespace / f"v{version}-{digest}.pickle"


def namespace_dir(namespace: str) -> Path:
    return cache_dir() / namespace


def list_entries(namespace: str) -> list[Path]:
    directory = namespace_dir(namespace)
    return sorted(directory.glob("*.pickle")) if directory.is_dir() else []


def load_entry(entry: Path, validator: Callable[[object], bool]) -> Any | None:
    """Return the cached object, or None for any unreadable/corrupt/mismatched entry."""
    if disabled():
        return None
    try:
        with open(entry, "rb") as f:
            value = _RestrictedUnpickler(f).load()
    except Exception:  # noqa: BLE001 -- a broken/incompatible cache must never break a command
        return None
    if not validator(value):
        return None
    with contextlib.suppress(OSError):
        entry.touch()
    return value


def _ensure_private_dir(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with contextlib.suppress(OSError):
        directory.chmod(0o700)


def store_entry(entry: Path, value: object, *, max_entries: int) -> None:
    """Atomically publish a cache entry, best-effort (never fail the command)."""
    if disabled():
        return
    tmp: Path | None = None
    try:
        _ensure_private_dir(entry.parent)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{entry.stem}.", suffix=".tmp", dir=entry.parent)
        tmp = Path(tmp_name)
        with os.fdopen(fd, "wb") as f:
            pickle.dump(value, f, protocol=pickle.HIGHEST_PROTOCOL)
        os.chmod(tmp, 0o600)
        os.replace(tmp, entry)
        tmp = None
        entries = sorted(entry.parent.glob("*.pickle"), key=lambda p: p.stat().st_mtime)
        for stale in entries[:-max_entries]:
            stale.unlink(missing_ok=True)
    except (OSError, pickle.PicklingError, TypeError, AttributeError):
        pass
    finally:
        if tmp is not None:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)


def clear_namespace(namespace: str) -> int:
    removed = 0
    for entry in list_entries(namespace):
        entry.unlink(missing_ok=True)
        removed += 1
    return removed


def namespace_stats(namespace: str) -> tuple[int, int]:
    """Return (entry count, total bytes) for a cache namespace."""
    entries = list_entries(namespace)
    try:
        total = sum(e.stat().st_size for e in entries)
    except OSError:
        total = 0
    return len(entries), total


def _entry_for(path: Path, digest: str | None) -> Path:
    return entry_path("objc", _FORMAT_VERSION, digest or digest_file(path))


def _is_analysis(value: object) -> bool:
    return all(hasattr(value, attr) for attr in ("classes", "classnames", "selectors", "methnames", "raw_data"))


def load(path: Path, *, digest: str | None = None) -> MachOAnalysis | None:
    """Return the cached ObjC analysis for `path`, or None on a miss."""
    if disabled():
        return None
    try:
        entry = _entry_for(path, digest)
    except OSError:
        return None
    return load_entry(entry, _is_analysis)


def store(path: Path, analysis: MachOAnalysis, *, digest: str | None = None) -> None:
    """Cache `analysis` for `path`. Best-effort: failures never escape."""
    if disabled():
        return
    raw_data, main_executable = analysis.raw_data, analysis.main_executable
    try:
        entry = _entry_for(path, digest)
        # raw_data and the temporary main_executable path are restored by the
        # caller; neither belongs in a content-addressed shared entry.
        analysis.raw_data = []
        analysis.main_executable = None
        try:
            store_entry(entry, analysis, max_entries=_MAX_ENTRIES)
        finally:
            analysis.raw_data, analysis.main_executable = raw_data, main_executable
    except OSError:
        analysis.raw_data, analysis.main_executable = raw_data, main_executable


def clear() -> int:
    """Delete every cached ObjC entry, returning how many were removed."""
    return clear_namespace("objc")
