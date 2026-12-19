# SPDX-License-Identifier: GPL-3.0-or-later
"""Minimal dotted-version comparison for CFBundleShortVersionString matching.

Non-numeric segments are stripped ("1.0.0-beta" parses to (1, 0, 0)), so
range matching treats suffixed and clean versions as equal. `VersionExact` in
patch/schema.py deliberately uses raw string equality instead -- exact:
"1.0.0" will not match a bundle whose version is "1.0.0-beta".
"""

from __future__ import annotations

import re


def _parse_segment(segment: str) -> int:
    # Take the leading digit run of each dot-separated component. Taking every
    # digit in a component would turn "1.0b2" into 1.2 and "1.2.3+4" into
    # 1.2.34; suffix text is deliberately ignored for range comparisons.
    match = re.search(r"\d+", segment)
    return int(match.group()) if match is not None else 0


def parse_version(v: str) -> tuple[int, ...]:
    parts = []
    for segment in v.split("."):
        parts.append(_parse_segment(segment))
    return tuple(parts)


def compare_versions(left: str, right: str) -> int:
    """Numeric dotted-version comparison with missing components treated as zero."""
    a = parse_version(left)
    b = parse_version(right)
    width = max(len(a), len(b))
    a += (0,) * (width - len(a))
    b += (0,) * (width - len(b))
    return (a > b) - (a < b)
