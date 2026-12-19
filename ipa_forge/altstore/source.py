# SPDX-License-Identifier: GPL-3.0-or-later
"""AltStore Classic source.json app-entry export.

A distribution metadata layer, deliberately kept separate from the signing
engine (see the architecture doc's AltStore-source-is-optional note) -- it
only describes an already-patched-and-signed .ipa, it never produces one.
"""

from __future__ import annotations

import json
import plistlib
import zipfile
from pathlib import Path
from typing import Any

from ipa_forge.bundle.plist import PlistError, validate_info_plist
from ipa_forge.fileio import atomic_write_text
from ipa_forge.manifest import sha256_of
from ipa_forge.paths import archive_path_for_app_relative
from ipa_forge.validators.ipa_validator import validate_ipa_structure


def _read_info_plist(ipa_path: Path, app_name: str) -> dict[str, Any]:
    try:
        with zipfile.ZipFile(ipa_path) as archive:
            raw = archive.read(archive_path_for_app_relative(app_name, "Info.plist"))
        info = plistlib.loads(raw)
    except (OSError, KeyError, zipfile.BadZipFile, plistlib.InvalidFileException, ValueError) as e:
        raise PlistError(
            f"cannot read {archive_path_for_app_relative(app_name, 'Info.plist')} from {ipa_path}: {e}"
        ) from e
    if not isinstance(info, dict):
        raise PlistError("Info.plist root must be a dictionary")
    validate_info_plist(info)
    return info


def build_app_entry(ipa_path: Path, download_url: str) -> dict[str, Any]:
    app_name = validate_ipa_structure(ipa_path)
    info = _read_info_plist(ipa_path, app_name)
    raw_name = info.get("CFBundleName")
    name = raw_name if isinstance(raw_name, str) and raw_name else info["CFBundleExecutable"]
    return {
        "name": name,
        "bundleIdentifier": info["CFBundleIdentifier"],
        "version": info.get("CFBundleShortVersionString", ""),
        "buildVersion": info.get("CFBundleVersion", ""),
        "downloadURL": download_url,
        "size": ipa_path.stat().st_size,
        "sha256": sha256_of(ipa_path),
    }


def write_source_json(entry: dict[str, Any], path: Path, source_name: str = "ipa-forge patched apps") -> None:
    source = {"name": source_name, "apps": [entry]}
    atomic_write_text(path, json.dumps(source, indent=2) + "\n")
