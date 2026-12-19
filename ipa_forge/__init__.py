# SPDX-License-Identifier: GPL-3.0-or-later
"""ipa-forge: generic, data-driven iOS IPA patcher."""

from __future__ import annotations

import re
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _installed_version
from pathlib import Path


def package_version() -> str:
    """Installed package version, falling back to pyproject.toml in a source checkout."""
    try:
        return _installed_version("ipa-forge")
    except PackageNotFoundError:
        pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
        try:
            match = re.search(r'^version = "([^"]+)"', pyproject.read_text(encoding="utf-8"), re.MULTILINE)
            if match:
                return match.group(1)
        except OSError:
            pass
        return "unknown"
