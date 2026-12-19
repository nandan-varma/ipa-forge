# SPDX-License-Identifier: GPL-3.0-or-later
"""Info.plist read/write helpers (binary or XML plist, transparently)."""

from __future__ import annotations

import plistlib
from pathlib import Path
from typing import Any

from ipa_forge.errors import IpaForgeError
from ipa_forge.fileio import atomic_write_bytes


class PlistError(ValueError, IpaForgeError):
    """Raised when a plist is malformed or missing required app metadata."""


def read_plist(path: Path) -> dict[str, Any]:
    with open(path, "rb") as f:
        data = plistlib.load(f)
    if not isinstance(data, dict):
        raise PlistError(f"plist '{path}' root must be a dictionary")
    return data


def write_plist(path: Path, data: dict[str, Any]) -> None:
    fmt = plistlib.FMT_XML
    try:
        existing = path.read_bytes()[:8]
    except OSError:
        existing = b""
    if existing.startswith(b"bplist"):
        fmt = plistlib.FMT_BINARY
    payload = plistlib.dumps(data, fmt=fmt)
    atomic_write_bytes(path, payload)


def validate_info_plist(info_plist: object) -> None:
    """Validate the shape/types of an app Info.plist before callers index it."""
    if not isinstance(info_plist, dict):
        raise PlistError("Info.plist root must be a dictionary")
    for key in ("CFBundleIdentifier", "CFBundleExecutable"):
        if key not in info_plist:
            raise PlistError(f"Info.plist is missing {key}")
        value = info_plist[key]
        if not isinstance(value, str) or not value.strip():
            raise PlistError(f"Info.plist {key} must be a non-empty string")
    for key in ("CFBundleShortVersionString", "CFBundleVersion"):
        if key in info_plist and not isinstance(info_plist[key], str):
            raise PlistError(f"Info.plist {key} must be a string")
