# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only fat/universal Mach-O architecture selection, backed by LIEF."""

from __future__ import annotations

from pathlib import Path

import lief

from ipa_forge.errors import IpaForgeError

# Enum members are hashable at runtime (mypy agrees); Pyright's reportUnhashable
# does not special-case enum members as dict keys (false positive).
_ARCH_NAMES: dict[lief.MachO.Header.CPU_TYPE, str] = {
    lief.MachO.Header.CPU_TYPE.ARM64: "arm64",  # pyright: ignore[reportUnhashable]
    lief.MachO.Header.CPU_TYPE.ARM: "armv7",  # pyright: ignore[reportUnhashable]
    lief.MachO.Header.CPU_TYPE.X86_64: "x86_64",  # pyright: ignore[reportUnhashable]
    lief.MachO.Header.CPU_TYPE.X86: "i386",  # pyright: ignore[reportUnhashable]
}


class NotMachOError(IpaForgeError):
    """Raised when the target file cannot be parsed as Mach-O at all."""


class AmbiguousArchError(IpaForgeError):
    """Raised when a fat/universal binary is targeted without an explicit `arch:` selector."""


class ArchNotFoundError(IpaForgeError):
    """Raised when an explicit `arch:` selector does not match any slice in the binary."""


def arch_name(binary: lief.MachO.Binary) -> str:
    """Canonical arch name (e.g. "arm64", "arm64e") for a parsed Mach-O slice."""
    cpu_type = binary.header.cpu_type
    if cpu_type == lief.MachO.Header.CPU_TYPE.ARM64:
        subtype = getattr(binary.header, "cpu_subtype", 0) & 0x00FFFFFF
        if subtype == 2:  # CPU_SUBTYPE_ARM64E
            return "arm64e"
    return _ARCH_NAMES.get(cpu_type, str(cpu_type))


def require_slice(fat: lief.MachO.FatBinary, index: int) -> lief.MachO.Binary:
    """LIEF's FatBinary.at() is typed as Optional; callers only use it after a
    non-empty length check, so a None here means the file changed under us."""
    binary = fat.at(index)
    if binary is None:
        raise NotMachOError(f"Mach-O slice {index} unexpectedly missing")
    return binary


def select_slice(
    fat: lief.MachO.FatBinary, arch: str | None = None, *, path_label: str = "binary"
) -> lief.MachO.Binary:
    """Select the requested slice from a parsed Mach-O container.

    Thin binaries validate an explicit `arch` selector against their actual
    slice instead of silently ignoring it. Universal binaries require an
    explicit selector and reject unknown/duplicate-looking names.
    """
    if len(fat) == 0:
        raise NotMachOError(f"{path_label} is not a valid Mach-O file")
    if len(fat) == 1:
        binary = require_slice(fat, 0)
        actual = arch_name(binary)
        if arch is not None and actual != arch:
            raise ArchNotFoundError(f"Architecture '{arch}' not found in {path_label}; available: [{actual}]")
        return binary

    available = [arch_name(require_slice(fat, i)) for i in range(len(fat))]
    if arch is None:
        raise AmbiguousArchError(
            f"{path_label} is a universal binary with architectures {available}; "
            "an explicit `arch:` selector is required in the patch definition"
        )
    for i in range(len(fat)):
        binary = require_slice(fat, i)
        if arch_name(binary) == arch:
            return binary
    raise ArchNotFoundError(f"Architecture '{arch}' not found in {path_label}; available: {available}")


def load_macho(path: Path, arch: str | None = None) -> lief.MachO.Binary:
    """Return the single Mach-O slice to operate on.

    Thin binaries are returned directly. Fat/universal binaries require an
    explicit `arch` selector -- silently picking "the first slice" would make
    patches applied to the wrong architecture on a per-device basis.
    """
    fat = lief.MachO.parse(str(path))
    if fat is None or len(fat) == 0:
        raise NotMachOError(f"{path} is not a valid Mach-O file")
    return select_slice(fat, arch, path_label=str(path))


def available_archs(path: Path) -> list[str]:
    fat = lief.MachO.parse(str(path))
    if fat is None or len(fat) == 0:
        raise NotMachOError(f"{path} is not a valid Mach-O file")
    return [arch_name(require_slice(fat, i)) for i in range(len(fat))]


_FAT_MAGICS = {
    0xCAFEBABE,
    0xCAFEBABF,
    0xBEBAFECA,
    0xBFBAFECA,
}


def _is_fat_file(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            header = f.read(4)
    except OSError:
        return False
    return len(header) == 4 and int.from_bytes(header, "big") in _FAT_MAGICS


def slice_byte_range(path: Path, arch: str | None = None) -> tuple[int, int]:
    """Return the (start, end) byte offsets of the selected arch's slice within
    the on-disk file. For thin (non-fat) binaries this is the whole file --
    used to bound binary-pattern search/replace to the correct architecture
    so a patch never silently lands in the wrong slice of a universal binary.
    """
    fat = lief.MachO.parse(str(path))
    if fat is None or len(fat) == 0:
        raise NotMachOError(f"{path} is not a valid Mach-O file")

    binary = select_slice(fat, arch, path_label=str(path))
    if len(fat) == 1 and not _is_fat_file(path):
        return 0, path.stat().st_size
    return binary.fat_offset, binary.fat_offset + binary.original_size
