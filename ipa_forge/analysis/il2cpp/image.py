# SPDX-License-Identifier: GPL-3.0-or-later
"""Arm64 Mach-O image and LC_FUNCTION_STARTS wrapper for the IL2CPP reader."""

from __future__ import annotations

from ipa_forge.machO.image import MachOImage as _SharedMachOImage
from ipa_forge.machO.image import MachOImageError as _MachOImageError
from ipa_forge.machO.image import Section
from ipa_forge.machO.image import arm64_slice_from_bytes as _shared_arm64_slice
from ipa_forge.machO.image import decode_function_starts as _shared_decode_function_starts

from .errors import Il2CppError

_POINTER_MASK = (1 << 36) - 1  # plain pointers and chained-fixup rebases both fit


def _arm64_slice(data: bytes) -> bytes:
    try:
        return _shared_arm64_slice(data)
    except _MachOImageError as e:
        raise Il2CppError(str(e)) from e


def decode_function_starts(data: bytes, dataoff: int, datasize: int, base: int) -> list[int]:
    try:
        return _shared_decode_function_starts(data, dataoff, datasize, base)
    except _MachOImageError as e:
        raise Il2CppError(str(e)) from e


class MachOImage(_SharedMachOImage):
    """The arm64 slice of a Mach-O file, addressable by VM address."""

    def __init__(self, data: bytes) -> None:
        try:
            super().__init__(data)
        except _MachOImageError as e:
            raise Il2CppError(str(e)) from e

    def pointer(self, addr: int) -> int:
        """Dereference a pointer slot, normalizing chained-fixup rebases."""
        return self.decode_pointer(self.u64(addr))

    def decode_pointer(self, value: int) -> int:
        if value == 0:
            return 0
        target = value & _POINTER_MASK
        # DYLD_CHAINED_PTR_64_OFFSET stores an offset from the image base.
        return target + self.base if target < self.base else target


__all__ = ["MachOImage", "Section", "_arm64_slice", "decode_function_starts"]
