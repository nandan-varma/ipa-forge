# SPDX-License-Identifier: GPL-3.0-or-later
"""Small read-only arm64 Mach-O image model shared by static decoders.

This intentionally parses only what the ObjC and IL2CPP metadata readers
need: the thin slice selection, segment/section table, file-offset mapping,
and LC_FUNCTION_STARTS. It is not a general Mach-O rewriting/disassembly
library; LIEF handles rewriting and symbol/security inspection elsewhere.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from ipa_forge.errors import IpaForgeError

CPU_TYPE_ARM64 = 0x0100000C
_LC_SEGMENT_64 = 0x19
_LC_FUNCTION_STARTS = 0x26
_S_ATTR_PURE_INSTRUCTIONS = 0x80000000
_ZEROFILL_TYPES = {0x1, 0xC, 0x12}  # S_ZEROFILL, S_GB_ZEROFILL, S_THREAD_LOCAL_ZEROFILL
_CPU_SUBTYPE_MASK = 0x00FFFFFF
_CPU_SUBTYPE_ARM64E = 2


class MachOImageError(ValueError, IpaForgeError):
    """Raised when a Mach-O image is malformed or an unsupported slice."""


@dataclass(frozen=True)
class Section:
    segname: str
    sectname: str
    addr: int
    size: int
    offset: int
    flags: int

    @property
    def is_zerofill(self) -> bool:
        return (self.flags & 0xFF) in _ZEROFILL_TYPES or self.offset == 0

    @property
    def is_code(self) -> bool:
        return bool(self.flags & _S_ATTR_PURE_INSTRUCTIONS)


def arm64_slice_from_bytes(data: bytes) -> bytes:
    """Return the preferred arm64 slice from a thin or universal Mach-O file.

    A universal file with both arm64 and arm64e prefers plain arm64; a
    universal file with only arm64e returns that slice and lets the caller's
    architecture policy reject or accept it. Little-endian fat headers are
    also accepted.
    """
    if len(data) < 4:
        raise MachOImageError("Mach-O file is truncated")
    magic_be = struct.unpack_from(">I", data, 0)[0]
    if magic_be in (0xCAFEBABE, 0xCAFEBABF):
        endian = ">"
        is_64_fat = magic_be == 0xCAFEBABF
    elif magic_be in (0xBEBAFECA, 0xBFBAFECA):
        endian = "<"
        is_64_fat = magic_be == 0xBFBAFECA
    else:
        return data
    if len(data) < 8:
        raise MachOImageError("universal binary header is truncated")
    nfat = struct.unpack_from(f"{endian}I", data, 4)[0]
    if not 1 <= nfat <= 1024:
        raise MachOImageError("universal binary has an invalid architecture count")
    arch_size = 32 if is_64_fat else 20
    candidates: list[tuple[int, int, int]] = []
    for i in range(nfat):
        start = 8 + i * arch_size
        if start + arch_size > len(data):
            raise MachOImageError("universal binary architecture table is truncated")
        if is_64_fat:
            cputype, cpusubtype, offset, size, _align, _reserved = struct.unpack_from(f"{endian}2I2Q2I", data, start)
        else:
            cputype, cpusubtype, offset, size, _align = struct.unpack_from(f"{endian}5I", data, start)
        if cputype == CPU_TYPE_ARM64 and offset + size <= len(data):
            candidates.append((cpusubtype & _CPU_SUBTYPE_MASK, offset, size))
    for subtype, offset, size in candidates:
        if subtype != _CPU_SUBTYPE_ARM64E:
            return data[offset : offset + size]
    if candidates:
        _subtype, offset, size = candidates[0]
        return data[offset : offset + size]
    raise MachOImageError("universal binary has no arm64 slice")


def arm64_slice_file(path: Path) -> bytes:
    return arm64_slice_from_bytes(path.read_bytes())


def decode_function_starts(data: bytes, dataoff: int, datasize: int, base: int) -> list[int]:
    """Decode LC_FUNCTION_STARTS: ULEB128 deltas from __TEXT start."""
    if dataoff < 0 or datasize < 0 or dataoff + datasize > len(data):
        raise MachOImageError("LC_FUNCTION_STARTS range is outside the file")
    starts: list[int] = []
    addr = base
    i, end = dataoff, dataoff + datasize
    while i < end:
        value = shift = 0
        while True:
            if i >= end or shift > 63:
                raise MachOImageError("LC_FUNCTION_STARTS contains an invalid ULEB128 value")
            byte = data[i]
            i += 1
            value |= (byte & 0x7F) << shift
            shift += 7
            if not byte & 0x80:
                break
        if value == 0:
            break
        addr += value
        starts.append(addr)
    return starts


def _cstr16(data: bytes, off: int) -> str:
    return data[off : off + 16].split(b"\0", 1)[0].decode("ascii", "replace")


class MachOImage:
    """A thin 64-bit arm64 Mach-O slice addressable by VM address."""

    def __init__(self, data: bytes) -> None:
        self.data = arm64_slice_from_bytes(data)
        if len(self.data) < 32:
            raise MachOImageError("Mach-O header is truncated")
        magic, cputype, cpusubtype, _, ncmds, sizeofcmds, _, _ = struct.unpack_from("<8I", self.data, 0)
        if magic != 0xFEEDFACF or cputype != CPU_TYPE_ARM64:
            raise MachOImageError("not a 64-bit arm64 Mach-O")
        if (cpusubtype & _CPU_SUBTYPE_MASK) == _CPU_SUBTYPE_ARM64E:
            raise MachOImageError("arm64e Mach-O is not supported by this reader")
        if ncmds > 100_000 or 32 + sizeofcmds > len(self.data):
            raise MachOImageError("Mach-O load commands are malformed")
        self.segments: list[tuple[str, int, int, int, int]] = []
        self.sections: list[Section] = []
        self.function_starts: list[int] = []
        function_starts_cmd: tuple[int, int] | None = None
        off = 32
        for _ in range(ncmds):
            if off + 8 > len(self.data):
                raise MachOImageError("Mach-O load command is truncated")
            cmd, cmdsize = struct.unpack_from("<2I", self.data, off)
            if cmdsize < 8 or off + cmdsize > len(self.data):
                raise MachOImageError("Mach-O load command has an invalid size")
            if cmd == _LC_SEGMENT_64:
                if cmdsize < 72:
                    raise MachOImageError("LC_SEGMENT_64 command is truncated")
                segname = _cstr16(self.data, off + 8)
                vmaddr, vmsize, fileoff, filesize = struct.unpack_from("<4Q", self.data, off + 24)
                nsects = struct.unpack_from("<I", self.data, off + 64)[0]
                if nsects > 100_000 or 72 + nsects * 80 > cmdsize:
                    raise MachOImageError("LC_SEGMENT_64 section table is malformed")
                self.segments.append((segname, vmaddr, vmsize, fileoff, filesize))
                for i in range(nsects):
                    s = off + 72 + i * 80
                    addr, size = struct.unpack_from("<2Q", self.data, s + 32)
                    offset = struct.unpack_from("<I", self.data, s + 48)[0]
                    flags = struct.unpack_from("<I", self.data, s + 64)[0]
                    section = Section(_cstr16(self.data, s + 16), _cstr16(self.data, s), addr, size, offset, flags)
                    if not section.is_zerofill and size and offset + size > len(self.data):
                        raise MachOImageError(
                            f"Mach-O section {section.segname},{section.sectname} is outside the file"
                        )
                    self.sections.append(section)
            elif cmd == _LC_FUNCTION_STARTS:
                if cmdsize < 16:
                    raise MachOImageError("LC_FUNCTION_STARTS command is truncated")
                function_starts_cmd = struct.unpack_from("<2I", self.data, off + 8)
            off += cmdsize
        self.base = next((vm for name, vm, _, _, _ in self.segments if name == "__TEXT"), 0)
        if function_starts_cmd is not None:
            self.function_starts = decode_function_starts(self.data, *function_starts_cmd, self.base)

    def section(self, sectname: str, segname: str | None = None) -> Section | None:
        for section in self.sections:
            if section.sectname == sectname and (segname is None or section.segname == segname):
                return section
        return None

    def offset_of(self, addr: int) -> int | None:
        for _, vmaddr, _, fileoff, filesize in self.segments:
            if vmaddr <= addr < vmaddr + filesize:
                return fileoff + addr - vmaddr
        return None

    def is_mapped(self, addr: int) -> bool:
        return addr != 0 and self.offset_of(addr) is not None

    def unpack(self, fmt: str, addr: int) -> tuple[int, ...]:
        off = self.offset_of(addr)
        if off is None:
            raise MachOImageError(f"address {addr:#x} is not file-backed")
        size = struct.calcsize(fmt)
        if off + size > len(self.data):
            raise MachOImageError(f"address {addr:#x} is outside the file")
        return struct.unpack_from(fmt, self.data, off)

    def u32(self, addr: int) -> int:
        return int(self.unpack("<I", addr)[0])

    def u64(self, addr: int) -> int:
        return int(self.unpack("<Q", addr)[0])

    def cstring(self, addr: int, limit: int = 512) -> str | None:
        off = self.offset_of(addr)
        if off is None:
            return None
        end = self.data.find(b"\0", off, off + limit)
        if end < 0:
            return None
        return self.data[off:end].decode("utf-8", "replace")

    def data_sections(self) -> Iterator[Section]:
        for section in self.sections:
            if section.segname.startswith("__DATA") and not section.is_zerofill:
                yield section
