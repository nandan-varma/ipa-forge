# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import struct
from pathlib import Path

import pytest

from ipa_forge.machO.image import MachOImage, MachOImageError, arm64_slice_from_bytes
from ipa_forge.machO.objc import analyze_macho


def test_arm64_slice_from_bytes_prefers_arm64_over_arm64e_and_handles_little_endian() -> None:
    # Big-endian 64-bit fat header with arm64e first and arm64 second -> arm64 wins.
    entries = b"".join(
        [
            struct.pack(">2I2Q2I", 0x0100000C, 2, 72, 4, 0, 0),
            struct.pack(">2I2Q2I", 0x0100000C, 0, 76, 4, 0, 0),
        ]
    )
    header = struct.pack(">II", 0xCAFEBABF, 2)
    data = header + entries + b"ARM1" + b"ARM2"
    assert arm64_slice_from_bytes(data) == b"ARM2"

    # Little-endian fat header (FAT_CIGAM) is also accepted.
    le_header = struct.pack("<II", 0xCAFEBABE, 1)
    le_entry = struct.pack("<5I", 0x0100000C, 0, 28, 4, 0)
    assert arm64_slice_from_bytes(le_header + le_entry + b"ARM!") == b"ARM!"


def test_arm64_slice_rejects_malformed_fat_header() -> None:
    with pytest.raises(MachOImageError, match="truncated"):
        arm64_slice_from_bytes(b"\x00\x01")
    with pytest.raises(MachOImageError, match="invalid architecture count"):
        arm64_slice_from_bytes(struct.pack(">II", 0xCAFEBABE, 0))
    with pytest.raises(MachOImageError, match="truncated"):
        arm64_slice_from_bytes(struct.pack(">II", 0xCAFEBABE, 1) + b"\x00")


def test_analyze_macho_rejects_arm64e_thin_binary(tmp_path: Path) -> None:
    path = tmp_path / "arm64e"
    data = bytearray(32)
    struct.pack_into("<8I", data, 0, 0xFEEDFACF, 0x0100000C, 2, 2, 0, 0, 0, 0)
    path.write_bytes(data)
    with pytest.raises(ValueError, match="arm64e"):
        analyze_macho(path, use_cache=False)


def test_analyze_macho_rejects_section_outside_file(tmp_path: Path) -> None:
    data = bytearray(184)
    struct.pack_into("<8I", data, 0, 0xFEEDFACF, 0x0100000C, 0, 2, 1, 152, 0, 0)
    struct.pack_into("<2I16s4Q4I", data, 32, 0x19, 152, b"__TEXT", 0x1000, 0x200, 0, 0x200, 0, 0, 1, 0)
    struct.pack_into(
        "<16s16s2QIIIIIIII",
        data,
        104,
        b"__text",
        b"__TEXT",
        0x1040,
        16,
        0x1000,
        0,
        0,
        0,
        0x80000000,
        0,
        0,
        0,
    )
    path = tmp_path / "bad"
    path.write_bytes(bytes(data))
    with pytest.raises(ValueError, match="outside the file"):
        analyze_macho(path, use_cache=False)
    with pytest.raises(MachOImageError):
        MachOImage(bytes(data))
