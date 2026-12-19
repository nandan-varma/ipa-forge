# SPDX-License-Identifier: GPL-3.0-or-later
"""Errors raised by the IL2CPP reverse-engineering reader."""

from __future__ import annotations

from ipa_forge.errors import IpaForgeError


class Il2CppError(IpaForgeError):
    """The app is not an IL2CPP build this module can read."""
