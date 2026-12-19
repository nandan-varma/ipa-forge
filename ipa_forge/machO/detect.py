# SPDX-License-Identifier: GPL-3.0-or-later
"""Lightweight Mach-O detection by magic number, used by the bundle inventory walker."""

from __future__ import annotations

import struct
from pathlib import Path

from ipa_forge.bundle.models import AppBundle, MachOKind
from ipa_forge.paths import archive_path_for_app_relative

_THIN_MAGICS = {
    0xFEEDFACE,  # MH_MAGIC (32-bit)
    0xFEEDFACF,  # MH_MAGIC_64
    0xCEFAEDFE,  # MH_CIGAM (32-bit, byte-swapped)
    0xCFFAEDFE,  # MH_CIGAM_64
}
_FAT_MAGICS = {
    0xCAFEBABE,  # FAT_MAGIC
    0xBEBAFECA,  # FAT_CIGAM
    0xCAFEBABF,  # FAT_MAGIC_64
    0xBFBAFECA,  # FAT_CIGAM_64
}
_KNOWN_CPU_TYPES = {
    7,  # x86
    0x01000007,  # x86_64
    12,  # arm
    0x0100000C,  # arm64
}


def _looks_like_fat_macho(path: Path, magic: int) -> bool:
    try:
        with open(path, "rb") as f:
            header = f.read(8)
            if len(header) < 8:
                return False
            little = magic in (0xBEBAFECA, 0xBFBAFECA)
            endian = "<" if little else ">"
            nfat = struct.unpack_from(f"{endian}I", header, 4)[0]
            if not 1 <= nfat <= 64:
                return False
            arch_size = 20 if magic in (0xCAFEBABE, 0xBEBAFECA) else 32
            file_size = path.stat().st_size
            table = f.read(nfat * arch_size)
            if len(table) != nfat * arch_size:
                return False
            for i in range(nfat):
                off = i * arch_size
                if arch_size == 20:
                    cputype, _sub, offset, size, _align = struct.unpack_from(f"{endian}5I", table, off)
                else:
                    cputype, _sub, offset, size, _align, _reserved = struct.unpack_from(f"{endian}2I2Q2I", table, off)
                if cputype not in _KNOWN_CPU_TYPES or offset < 8 + nfat * arch_size or offset + size > file_size:
                    return False
            return True
    except OSError:
        return False


def is_macho_file(path: Path) -> bool:
    if not path.is_file() or path.is_symlink():
        return False
    try:
        with open(path, "rb") as f:
            header = f.read(4)
    except OSError:
        return False
    if len(header) < 4:
        return False
    (magic,) = struct.unpack(">I", header)
    if magic in _THIN_MAGICS:
        return True
    if magic in _FAT_MAGICS:
        return _looks_like_fat_macho(path, magic)
    return False


def bundle_executable_paths(bundle: AppBundle, kinds: set[MachOKind] | None = None) -> list[Path]:
    """Every on-disk executable in the bundle, main binary first: the main
    executable plus each `MachOTarget` whose `kind` is in `kinds` (default:
    every kind -- main, framework, dylib, appex, watch_app, other). Callers
    doing a narrower analysis (e.g. hook verification, which only cares
    about app code) pass an explicit, smaller `kinds` set."""
    paths = [bundle.root / bundle.main_executable_name]
    for target in bundle.executables:
        # the main executable is always target.kind == "main" and already
        # covered by the first line above -- skip it here or it'd be listed
        # (and analyzed) twice.
        if target.kind == "main":
            continue
        if kinds is None or target.kind in kinds:
            paths.append(target.path)
    return [p for p in paths if p.is_file()]


def bundle_executable_labels(bundle: AppBundle) -> dict[Path, str]:
    """Map each executable path to its archive-relative label (``Payload/...``)."""
    labels = {
        bundle.root / bundle.main_executable_name: archive_path_for_app_relative(
            bundle.root.name, bundle.main_executable_name
        )
    }
    for target in bundle.executables:
        if target.kind != "main":
            labels[target.path] = target.bundle_relative
    return labels
