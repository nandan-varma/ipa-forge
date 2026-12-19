# SPDX-License-Identifier: GPL-3.0-or-later
"""Bundle-relative path resolution shared by patch operations that touch
files inside the app bundle (resource_replace/add/remove, plist_edit)."""

from __future__ import annotations

from pathlib import Path, PurePosixPath

from ipa_forge.errors import IpaForgeError
from ipa_forge.paths import InvalidPathError, normalize_relative


class BundlePathError(IpaForgeError):
    """Raised when a bundle-relative path would escape the app bundle root."""


def _relative_parts(relative: str) -> tuple[str, ...]:
    if not relative or not relative.strip():
        raise BundlePathError("bundle-relative path must not be empty")
    if "\0" in relative:
        raise BundlePathError("bundle-relative path contains a NUL byte")
    pure = PurePosixPath(relative)
    if pure.is_absolute():
        raise BundlePathError(f"destination '{relative}' must be bundle-relative")
    if any(part == ".." for part in pure.parts):
        raise BundlePathError(f"destination '{relative}' escapes the app bundle root")
    try:
        normalized = normalize_relative(relative)
    except InvalidPathError as e:
        raise BundlePathError(str(e)) from e
    return tuple(normalized.split("/"))


def validate_bundle_relative_path(relative: str) -> None:
    """Raise BundlePathError unless `relative` is a safe non-root bundle path."""
    _relative_parts(relative)


def resolve_bundle_path(bundle_root: Path, relative: str) -> Path:
    bundle_root = bundle_root.resolve()
    parts = _relative_parts(relative)
    candidate = (bundle_root.joinpath(*parts)).resolve()
    if candidate == bundle_root or bundle_root not in candidate.parents:
        raise BundlePathError(f"destination '{relative}' escapes the app bundle root")
    return candidate


def resolve_bundle_path_for_removal(bundle_root: Path, relative: str) -> Path:
    """Resolve a removal target without following a symlink in the final
    component (removing a link must unlink the link, not its target)."""
    bundle_root = bundle_root.resolve()
    parts = _relative_parts(relative)
    parent = bundle_root.joinpath(*parts[:-1]).resolve()
    if parent != bundle_root and bundle_root not in parent.parents:
        raise BundlePathError(f"destination '{relative}' escapes the app bundle root")
    candidate = parent / parts[-1]
    # If the final component is not a symlink, make sure a regular path still
    # cannot resolve outside the root through a race or unusual filesystem.
    if not candidate.is_symlink():
        resolved = candidate.resolve()
        if resolved == bundle_root or bundle_root not in resolved.parents:
            raise BundlePathError(f"destination '{relative}' escapes the app bundle root")
    return candidate
