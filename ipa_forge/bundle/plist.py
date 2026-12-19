# SPDX-License-Identifier: GPL-3.0-or-later
"""Info.plist read/write helpers (binary or XML plist, transparently)."""

from __future__ import annotations

import os
import plistlib
import tempfile
from pathlib import Path
from typing import Any


class PlistError(ValueError):
    """Raised when a plist is malformed or missing required app metadata."""


def read_plist(path: Path) -> dict[str, Any]:
    with open(path, "rb") as f:
        data = plistlib.load(f)
    if not isinstance(data, dict):
        raise PlistError(f"plist '{path}' root must be a dictionary")
    return data


def write_plist(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            plistlib.dump(data, f)
        tmp_path.replace(path)
    finally:
        tmp_path.unlink(missing_ok=True)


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
