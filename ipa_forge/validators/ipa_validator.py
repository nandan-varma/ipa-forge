# SPDX-License-Identifier: GPL-3.0-or-later
"""Validates raw .ipa structure before extraction (stage 1 of the pipeline)."""

from __future__ import annotations

import posixpath
import stat
import zipfile
from pathlib import Path

from ipa_forge.bundle.ipa import extract_ipa
from ipa_forge.errors import IpaForgeError

MAX_ARCHIVE_ENTRIES = 200_000
MAX_UNCOMPRESSED_BYTES = 16 * 1024 * 1024 * 1024
MAX_SYMLINK_TARGET_BYTES = 4096


class IpaValidationError(IpaForgeError):
    pass


def _validated_entry_name(info: zipfile.ZipInfo) -> str:
    name = info.filename
    if not name or "\0" in name or "\\" in name:
        raise IpaValidationError(f"IPA contains an invalid archive entry name: {name!r}")
    is_dir = info.is_dir()
    candidate = name[:-1] if is_dir and name.endswith("/") else name
    pure = posixpath.normpath(candidate)
    if candidate.startswith("/") or pure in ("", ".", "..") or pure.startswith("../") or "/../" in f"/{candidate}/":
        raise IpaValidationError(f"IPA contains an unsafe archive entry path: {name}")
    if is_dir and not name.endswith("/"):
        raise IpaValidationError(f"IPA directory entry is malformed: {name}")
    return name


def validate_and_extract(ipa: Path, dest: Path) -> Path:
    """Validate archive structure and extract; raises ValueError on bad input."""
    try:
        validate_ipa_structure(ipa)
    except IpaValidationError as e:
        raise ValueError(str(e)) from e
    return extract_ipa(ipa, dest)


def validate_ipa_structure(ipa_path: Path) -> str:
    """Validate that ipa_path is a well-formed zip with exactly one Payload/*.app.

    Returns the app bundle's directory name (e.g. "MyApp.app").
    """
    if not ipa_path.is_file():
        raise IpaValidationError(f"{ipa_path} does not exist")
    if not zipfile.is_zipfile(ipa_path):
        raise IpaValidationError(f"{ipa_path} is not a valid zip archive")

    try:
        with zipfile.ZipFile(ipa_path) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ARCHIVE_ENTRIES:
                raise IpaValidationError(f"IPA contains too many entries ({len(infos)} > {MAX_ARCHIVE_ENTRIES})")
            if sum(i.file_size for i in infos) > MAX_UNCOMPRESSED_BYTES:
                raise IpaValidationError("IPA uncompressed size exceeds the safety limit")
            names = zf.namelist()
            if len(names) != len(set(names)):
                raise IpaValidationError("IPA contains duplicate archive entry names")
            for info in infos:
                _validated_entry_name(info)

            app_dirs: set[str] = set()
            symlinks: dict[str, str] = {}
            for info in infos:
                parts = info.filename.rstrip("/").split("/")
                if parts[0] != "Payload":
                    continue
                if len(parts) >= 2 and parts[1].endswith(".app"):
                    if len(parts) >= 3 or info.is_dir():
                        app_dirs.add(parts[1])
                    if info.is_dir():
                        continue
                    if len(parts) == 2:
                        continue
                mode = info.external_attr >> 16
                if stat.S_ISLNK(mode):
                    try:
                        target = zf.read(info).decode("utf-8", "strict")
                    except (UnicodeDecodeError, OSError, zipfile.BadZipFile) as e:
                        raise IpaValidationError(f"IPA symlink {info.filename!r} has an unreadable target") from e
                    if len(target.encode("utf-8")) > MAX_SYMLINK_TARGET_BYTES:
                        raise IpaValidationError(f"IPA symlink {info.filename!r} target is too long")
                    if not target or target.startswith("/"):
                        raise IpaValidationError(f"IPA symlink {info.filename!r} has an absolute target")
                    link_dir = posixpath.dirname(info.filename)
                    resolved = posixpath.normpath(posixpath.join(link_dir, target))
                    if resolved.startswith("../") or not resolved.startswith("Payload/"):
                        raise IpaValidationError(f"IPA symlink {info.filename!r} escapes Payload/")
                    symlinks[info.filename] = resolved

            if not any(n.startswith("Payload/") for n in names):
                raise IpaValidationError("IPA does not contain a Payload/ directory")
            if len(app_dirs) == 0:
                raise IpaValidationError("No Payload/*.app found in IPA")
            if len(app_dirs) > 1:
                raise IpaValidationError(
                    f"Expected exactly one Payload/*.app, found {len(app_dirs)}: {sorted(app_dirs)}"
                )

            app_name = next(iter(app_dirs))
            app_prefix = f"Payload/{app_name}/"
            for link, resolved in symlinks.items():
                if not resolved.startswith(app_prefix) or resolved == app_prefix.rstrip("/"):
                    raise IpaValidationError(f"IPA symlink {link!r} points outside {app_prefix}")
                if any(name.startswith(link + "/") for name in names):
                    raise IpaValidationError(f"IPA embeds files through symlink {link!r}")
            return app_name
    except zipfile.BadZipFile as e:
        raise IpaValidationError(f"{ipa_path} is not a valid zip archive: {e}") from e
