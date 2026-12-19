# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared base class for expected, user-facing ipa-forge errors.

Most domain modules define their own exception type with a specific message;
inheriting from ``IpaForgeError`` lets CLI, GUI, and pipeline boundaries catch
the whole family plus built-in I/O/validation errors without maintaining a
brittle list of concrete classes.
"""

from __future__ import annotations


class IpaForgeError(Exception):
    """Base class for expected ipa-forge failures."""
