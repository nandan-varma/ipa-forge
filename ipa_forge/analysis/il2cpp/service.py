# SPDX-License-Identifier: GPL-3.0-or-later
"""Bundle entry points and content-addressed caching for the IL2CPP index."""

from __future__ import annotations

import hashlib
from pathlib import Path

from ipa_forge.machO import cache

from .errors import Il2CppError
from .index import Il2CppIndex, build_index
from .metadata import METADATA_RELATIVE_PATH, UNITY_FRAMEWORK_RELATIVE_PATH

_CACHE_FORMAT = 2
_CACHE_MAX_ENTRIES = 4


def find_il2cpp_files(app_root: Path, main_executable: str) -> tuple[Path, Path]:
    """(code binary, global-metadata.dat) for an extracted .app, or raise."""
    metadata = app_root / METADATA_RELATIVE_PATH
    if not metadata.is_file():
        raise Il2CppError(f"not a Unity IL2CPP app: {METADATA_RELATIVE_PATH} is missing")
    framework = app_root / UNITY_FRAMEWORK_RELATIVE_PATH
    return (framework if framework.is_file() else app_root / main_executable), metadata


def index_for_app(app_root: Path, main_executable: str) -> Il2CppIndex:
    """Build (or load from the content-addressed cache) the index for an app.
    Shares the Mach-O analysis cache's location and ``FORGE_NO_CACHE`` switch."""
    binary, metadata = find_il2cpp_files(app_root, main_executable)
    entry: Path | None = None
    if not cache.disabled():
        digest = hashlib.sha256()
        for path in (binary, metadata):
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 22), b""):
                    digest.update(chunk)
        entry = cache.entry_path("il2cpp", _CACHE_FORMAT, digest.hexdigest())
        cached = cache.load_entry(
            entry,
            lambda value: all(
                hasattr(value, attr)
                for attr in ("binary", "metadata_version", "method_names", "function_starts", "functions")
            ),
        )
        if cached is not None:
            return cached
    index = build_index(binary, metadata)
    if entry is not None:
        cache.store_entry(entry, index, max_entries=_CACHE_MAX_ENTRIES)
    return index


def cache_directory() -> Path:
    return cache.namespace_dir("il2cpp")


def clear_cache() -> int:
    return cache.clear_namespace("il2cpp")


__all__ = ["find_il2cpp_files", "index_for_app", "cache_directory", "clear_cache"]
