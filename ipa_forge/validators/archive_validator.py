# SPDX-License-Identifier: GPL-3.0-or-later
"""Final validation (pipeline stage 17): re-extract the produced IPA from
scratch and re-run structural validation, to catch corruption introduced by
the repackaging step itself rather than trusting the in-memory state."""

from __future__ import annotations

from pathlib import Path

from ipa_forge.bundle.ipa import extract_ipa, load_bundle
from ipa_forge.errors import IpaForgeError
from ipa_forge.validators.bundle_validator import validate_bundle
from ipa_forge.validators.ipa_validator import validate_ipa_structure


class ArchiveValidationError(IpaForgeError):
    pass


def _nested_bundle_dir(target_path: Path, app_root: Path) -> Path | None:
    for parent in target_path.parents:
        if parent == app_root:
            return None
        if parent.name.endswith((".appex", ".app")):
            return parent
    return None


def validate_final_archive(ipa_path: Path, tmp_dir: Path, *, expect_profile: bool = True) -> None:
    validate_ipa_structure(ipa_path)
    app_path = extract_ipa(ipa_path, tmp_dir)
    bundle = load_bundle(app_path)
    validate_bundle(bundle)

    if expect_profile:
        profile_path = bundle.root / "embedded.mobileprovision"
        if not profile_path.is_file():
            raise ArchiveValidationError(f"final archive is missing embedded.mobileprovision at {profile_path}")
        checked: set[Path] = {bundle.root}
        for target in bundle.executables:
            if target.kind not in ("appex", "watch_app") or not target.bundle_id:
                continue
            bundle_dir = _nested_bundle_dir(target.path, bundle.root)
            if bundle_dir is None or bundle_dir in checked:
                continue
            checked.add(bundle_dir)
            nested_profile = bundle_dir / "embedded.mobileprovision"
            if not nested_profile.is_file():
                raise ArchiveValidationError(f"final archive is missing embedded.mobileprovision at {nested_profile}")
