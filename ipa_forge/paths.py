# SPDX-License-Identifier: GPL-3.0-or-later
"""Canonical path vocabulary for bundle/app/archive-relative paths.

Three contexts exist in the codebase:
- filesystem paths inside an extracted bundle;
- app-root-relative paths stored in manifests (e.g. ``Frameworks/Foo``);
- archive paths (``Payload/<App>.app/...``), plus legacy absolute manifests
  that recorded temporary extraction paths.

All conversions and traversal checks live here so callers do not grow
incompatible ad-hoc path parsers.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath

from ipa_forge.errors import IpaForgeError


class InvalidPathError(ValueError, IpaForgeError):
    """Raised when a relative/manifest/archive path is malformed or unsafe."""


def normalize_relative(path: str, *, allow_empty: bool = False) -> str:
    """Validate and normalize a safe forward-slash relative path."""
    if not isinstance(path, str):
        raise TypeError("path must be a string")
    if "\0" in path or "\\" in path:
        raise InvalidPathError(f"invalid relative path: {path!r}")
    if not path:
        if allow_empty:
            return ""
        raise InvalidPathError("path must not be empty")
    pure = PurePosixPath(path)
    if pure.is_absolute() or ".." in pure.parts:
        raise InvalidPathError(f"invalid relative path: {path}")
    parts = tuple(part for part in pure.parts if part not in ("", "."))
    if not parts:
        if allow_empty:
            return ""
        raise InvalidPathError("path must name a file or directory inside the bundle")
    return "/".join(parts)


def app_relative_from_filesystem(path: Path, app_root: Path) -> str:
    """Convert a path inside `app_root` to the manifest's app-relative form."""
    resolved = path.resolve()
    root = app_root.resolve()
    try:
        relative = resolved.relative_to(root)
    except ValueError as e:
        raise InvalidPathError(f"path '{path}' is outside app bundle '{app_root}'") from e
    return relative.as_posix()


def archive_path_for_app_relative(app_name: str, app_relative: str) -> str:
    normalized = normalize_relative(app_relative, allow_empty=True)
    base = f"Payload/{app_name}/"
    return base + normalized if normalized else base.rstrip("/")


def _normalize_manifest_path(path: str) -> str:
    try:
        return normalize_relative(path)
    except InvalidPathError as e:
        raise InvalidPathError(f"invalid manifest file path: {path}") from e


def app_relative_from_manifest_path(path: str, app_name: str) -> str:
    """Convert a new app-relative manifest path or legacy archive path."""
    if not isinstance(path, str):
        raise TypeError("manifest file paths must be strings")
    if path.startswith("Payload/"):
        clean = _normalize_manifest_path(path)
        parts = clean.split("/")
        if len(parts) < 2 or parts[0] != "Payload" or parts[1] != app_name:
            raise InvalidPathError(f"manifest file path is outside the app bundle: {path}")
        return "/".join(parts[2:])
    if path.startswith("/"):
        marker = "/Payload/"
        if marker not in path:
            raise InvalidPathError(f"invalid legacy manifest file path: {path}")
        tail = path.split(marker, 1)[1]
        return app_relative_from_manifest_path("Payload/" + tail, app_name)
    return _normalize_manifest_path(path)


def archive_app_name(prefix: str) -> str:
    """Extract <App>.app from a ``Payload/<App>.app/`` archive prefix."""
    parts = PurePosixPath(prefix).parts
    if len(parts) < 2 or parts[0] != "Payload":
        raise InvalidPathError(f"invalid archive app prefix: {prefix}")
    return parts[1]


def app_relative_from_archive_path(path: str) -> str:
    """Strip the leading ``Payload/<App>.app/`` prefix from an archive path."""
    clean = normalize_relative(path)
    parts = clean.split("/")
    if len(parts) < 2 or parts[0] != "Payload" or not parts[1].endswith(".app"):
        raise InvalidPathError(f"path is not inside a Payload/<App>.app bundle: {path}")
    return "/".join(parts[2:])
