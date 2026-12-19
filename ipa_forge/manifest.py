# SPDX-License-Identifier: GPL-3.0-or-later
"""Structured manifest emitted after patch application, before signing --
makes debugging a failed install possible independent of signing outcome.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ipa_forge.fileio import sha256_of
from ipa_forge.patch.base import PatchResult
from ipa_forge.paths import app_relative_from_filesystem


@dataclass
class ProfileManifestEntry:
    uuid: str
    team_id: str
    expiration: str


@dataclass
class Manifest:
    input_sha256: str
    bundle_id: str
    version: str
    build: str
    patches_applied: list[dict[str, Any]] = field(default_factory=list)
    files_added: list[str] = field(default_factory=list)
    files_modified: list[str] = field(default_factory=list)
    files_removed: list[str] = field(default_factory=list)
    macho_modified: list[str] = field(default_factory=list)
    hook_report: list[dict[str, Any]] = field(default_factory=list)
    profile: ProfileManifestEntry | None = None
    signing_profiles: list[dict[str, Any]] = field(default_factory=list)
    output_sha256: str | None = None

    @classmethod
    def from_patch_results(
        cls,
        input_ipa: Path,
        bundle_id: str,
        version: str,
        build: str,
        results: list[PatchResult],
        *,
        bundle_root: Path | None = None,
    ) -> Manifest:
        manifest = cls(input_sha256=sha256_of(input_ipa), bundle_id=bundle_id, version=version, build=build)
        for result in results:
            # Required envelope fields win over operation-specific evidence.
            entry = {**result.details, "id": result.op_id, "status": result.status, "message": result.message}
            manifest.patches_applied.append(entry)
            touched = [
                app_relative_from_filesystem(p, bundle_root) if bundle_root else str(p) for p in result.files_touched
            ]
            for target_list, category in (
                (manifest.files_added, "added"),
                (manifest.files_removed, "removed"),
                (manifest.files_modified, "modified"),
            ):
                if result.category == category:
                    for path in touched:
                        if path not in target_list:
                            target_list.append(path)
            if result.macho_modified:
                for path in touched:
                    if path not in manifest.macho_modified:
                        manifest.macho_modified.append(path)
        return manifest

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, default=str)
