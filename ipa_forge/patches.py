# SPDX-License-Identifier: GPL-3.0-or-later
"""Patch-set registry: one canonical definition per app.

The layout convention: ``patches/<app>/<app>.yaml`` (version lives *inside*
the definition's ``target.version``, not in the directory name). The GUI and
CLI use this to discover which patch set applies to a given IPA and to warn
on version mismatch without blocking.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from ipa_forge.patch.loader import PatchLoadError, load_patch_definition
from ipa_forge.patch.schema import VersionExact, VersionRange

_DEFAULT_PATCHES_DIR = Path(__file__).resolve().parent.parent / "patches"


def patches_root() -> Path:
    """The patch-set root; overridable via IPA_FORGE_PATCHES_DIR (tests use
    a temporary tree instead of the repo's patch sets)."""
    override = os.environ.get("IPA_FORGE_PATCHES_DIR")
    return Path(override) if override else _DEFAULT_PATCHES_DIR


@dataclass(frozen=True)
class PatchSet:
    name: str  # directory name, e.g. "myapp"
    definition: Path  # path to the canonical <app>.yaml
    bundle_id: str
    target_version: VersionExact | VersionRange

    @property
    def version_spec(self) -> str:
        version = self.target_version
        if isinstance(version, VersionExact):
            return f"exact: {version.exact}"
        return f"min: {version.min} max: {version.max}"

    @property
    def version_exact(self) -> str | None:
        return self.target_version.exact if isinstance(self.target_version, VersionExact) else None


def discover_patch_sets(patches_dir: Path | None = None) -> list[PatchSet]:
    """Scan ``patches/*/<name>.yaml`` (the canonical definition per app)."""
    base = patches_dir or patches_root()
    if not base.is_dir():
        return []
    sets: list[PatchSet] = []
    for app_dir in sorted(base.iterdir()):
        if not app_dir.is_dir() or app_dir.name.startswith("."):
            continue
        candidate = app_dir / f"{app_dir.name}.yaml"
        if not candidate.is_file():
            continue
        try:
            definition = load_patch_definition(candidate)
        except PatchLoadError:
            continue  # not a definition we can parse; skip
        sets.append(
            PatchSet(
                name=app_dir.name,
                definition=candidate,
                bundle_id=definition.target.bundle_id,
                target_version=definition.target.version,
            )
        )
    return sets


def find_patch_sets_for_bundle(bundle_id: str, patches_dir: Path | None = None) -> list[PatchSet]:
    return [p for p in discover_patch_sets(patches_dir) if p.bundle_id == bundle_id]
