# SPDX-License-Identifier: GPL-3.0-or-later
"""global-metadata.dat v31 parser and registration locators for IL2CPP."""

from __future__ import annotations

import bisect
import struct
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from .errors import Il2CppError
from .image import MachOImage

METADATA_RELATIVE_PATH = Path("Data/Managed/Metadata/global-metadata.dat")
UNITY_FRAMEWORK_RELATIVE_PATH = Path("Frameworks/UnityFramework.framework/UnityFramework")

SUPPORTED_METADATA_VERSIONS = (31,)

_METADATA_SANITY = 0xFAB11BAF

# Metadata v31 section order (pairs of int32 offset/size after sanity+version)
# and the struct sizes this module relies on. Validated against the file.
_SECTIONS = (
    "string_literals",
    "string_literal_data",
    "strings",
    "events",
    "properties",
    "methods",
    "parameter_default_values",
    "field_default_values",
    "field_and_parameter_default_value_data",
    "field_marshaled_sizes",
    "parameters",
    "fields",
    "generic_parameters",
    "generic_parameter_constraints",
    "generic_containers",
    "nested_types",
    "interfaces",
    "vtable_methods",
    "interface_offsets",
    "type_definitions",
    "images",
    "assemblies",
    "field_refs",
)
_SECTION_FORMATS = {
    "string_literals": "<II",
    "methods": "<7i4H",
    "fields": "<3i",
    "generic_parameters": "<2i2h2H",
    "type_definitions": "<16i8H2I",
    "images": "<10i",
    "field_refs": "<2i",
}
_STRUCT_SIZES = {name: struct.calcsize(fmt) for name, fmt in _SECTION_FORMATS.items()}

USAGE_KINDS = {1: "type", 2: "type", 3: "method", 4: "field", 5: "string", 6: "method"}
_PRIMITIVES = {
    0x01: "void",
    0x02: "bool",
    0x03: "char",
    0x04: "sbyte",
    0x05: "byte",
    0x06: "short",
    0x07: "ushort",
    0x08: "int",
    0x09: "uint",
    0x0A: "long",
    0x0B: "ulong",
    0x0C: "float",
    0x0D: "double",
    0x0E: "string",
    0x16: "TypedReference",
    0x18: "IntPtr",
    0x19: "UIntPtr",
    0x1C: "object",
}


@dataclass(frozen=True)
class TypeDefinition:
    name: str
    namespace: str
    declaring_type_index: int  # index into the registration's Il2CppType table, -1 if top level
    field_start: int


@dataclass(frozen=True)
class MethodDefinition:
    name: str
    declaring_type: int  # TypeDefinitionIndex
    token: int


@dataclass(frozen=True)
class ImageDefinition:
    name: str
    type_start: int
    type_count: int


class Metadata:
    """The parts of global-metadata.dat needed to name code and decode slots."""

    def __init__(self, data: bytes) -> None:
        if len(data) < 0x100:
            raise Il2CppError("global-metadata.dat is truncated")
        sanity, version = struct.unpack_from("<2I", data, 0)
        if sanity != _METADATA_SANITY:
            raise Il2CppError("global-metadata.dat has a bad magic (encrypted or not IL2CPP metadata)")
        if version not in SUPPORTED_METADATA_VERSIONS:
            raise Il2CppError(
                f"IL2CPP metadata v{version} is not supported (supported: "
                f"{', '.join(map(str, SUPPORTED_METADATA_VERSIONS))}); use Cpp2IL for other versions"
            )
        self.version = version
        self.data = data
        pairs = struct.unpack_from(f"<{2 * len(_SECTIONS)}i", data, 8)
        self._sections = {name: (pairs[2 * i], pairs[2 * i + 1]) for i, name in enumerate(_SECTIONS)}
        for name, (off, length) in self._sections.items():
            if off < 0 or length < 0 or off + length > len(data):
                raise Il2CppError(f"metadata section {name} is outside the file")
        for name, size in _STRUCT_SIZES.items():
            _off, length = self._sections[name]
            if length % size:
                raise Il2CppError(f"metadata section {name} does not match the v{version} layout")

        lit_off, lit_size = self._sections["string_literals"]
        data_off, literal_data_size = self._sections["string_literal_data"]
        literals: list[str] = []
        literal_records = struct.iter_unpack(_SECTION_FORMATS["string_literals"], data[lit_off : lit_off + lit_size])
        for length, index in literal_records:
            if index > literal_data_size or length > literal_data_size - index:
                raise Il2CppError("string literal points outside string_literal_data")
            literals.append(data[data_off + index : data_off + index + length].decode("utf-8", "replace"))
        self.string_literals = literals
        self.type_definitions = [
            TypeDefinition(self.string(f[0]), self.string(f[1]), f[3], f[8]) for f in self._records("type_definitions")
        ]
        self.methods = [MethodDefinition(self.string(f[0]), f[1], f[6]) for f in self._records("methods")]
        self.images = [ImageDefinition(self.string(f[0]), f[2], f[3]) for f in self._records("images")]
        self.field_refs = list(self._records("field_refs"))
        self.field_names = [self.string(f[0]) for f in self._records("fields")]
        self.generic_parameter_names = [self.string(f[1]) for f in self._records("generic_parameters")]
        if any(
            img.type_start < 0 or img.type_count < 0 or img.type_start + img.type_count > len(self.type_definitions)
            for img in self.images
        ):
            raise Il2CppError("metadata image type range is out of bounds")
        if sum(i.type_count for i in self.images) != len(self.type_definitions):
            raise Il2CppError("metadata images do not cover the type definitions (unsupported layout)")
        self._image_starts = sorted((img.type_start, n) for n, img in enumerate(self.images))

    def _records(self, name: str) -> Iterator[tuple[int, ...]]:
        off, length = self._sections[name]
        return struct.iter_unpack(_SECTION_FORMATS[name], self.data[off : off + length])

    def string(self, index: int) -> str:
        strings_off, strings_size = self._sections["strings"]
        if index < 0 or index >= strings_size:
            raise Il2CppError(f"metadata string index {index} is out of range")
        off = strings_off + index
        end = self.data.find(b"\0", off, strings_off + strings_size)
        if end < 0:
            raise Il2CppError(f"metadata string at index {index} is not null-terminated")
        return self.data[off:end].decode("utf-8", "replace")

    def image_of_type(self, type_index: int) -> ImageDefinition | None:
        if not 0 <= type_index < len(self.type_definitions):
            return None
        pos = bisect.bisect_right(self._image_starts, (type_index, len(self.images))) - 1
        if pos < 0:
            return None
        image = self.images[self._image_starts[pos][1]]
        return image if image.type_start <= type_index < image.type_start + image.type_count else None


@dataclass
class MetadataRegistration:
    address: int
    generic_insts: int
    generic_method_table_count: int
    generic_method_table: int
    types_count: int
    types: int
    method_specs_count: int
    method_specs: int


def find_metadata_registration(image: MachOImage, type_definition_count: int) -> MetadataRegistration:
    """Locate Il2CppMetadataRegistration: fieldOffsetsCount and
    typeDefinitionsSizesCount (qwords 10 and 12) both equal the number of type
    definitions, with valid pointers beside them."""
    needle = struct.pack("<Q", type_definition_count)
    for section in image.data_sections():
        blob = image.data[section.offset : section.offset + section.size]
        pos = blob.find(needle)
        while pos >= 0:
            start = pos - 80
            if start >= 0 and start % 8 == 0 and start + 128 <= len(blob):
                q = struct.unpack_from("<16Q", blob, start)
                if (
                    q[10] == q[12] == type_definition_count
                    and 0 < q[6] < 10_000_000
                    and all(image.is_mapped(image.decode_pointer(q[i])) for i in (3, 7, 9, 11, 13) if q[i - 1])
                ):
                    return MetadataRegistration(
                        address=section.addr + start,
                        generic_insts=image.decode_pointer(q[3]),
                        generic_method_table_count=int(q[4] & 0xFFFFFFFF),
                        generic_method_table=image.decode_pointer(q[5]),
                        types_count=int(q[6] & 0xFFFFFFFF),
                        types=image.decode_pointer(q[7]),
                        method_specs_count=int(q[8] & 0xFFFFFFFF),
                        method_specs=image.decode_pointer(q[9]),
                    )
            pos = blob.find(needle, pos + 8)
    raise Il2CppError("IL2CPP metadata registration not found in the binary")


@dataclass(frozen=True)
class CodeGenModule:
    name: str
    method_pointer_count: int
    method_pointers: int


def find_code_gen_modules(image: MachOImage, image_names: list[str]) -> tuple[dict[str, CodeGenModule], int]:
    """Locate Il2CppCodeRegistration.codeGenModules: a count equal to the
    number of metadata images followed by a pointer to that many
    Il2CppCodeGenModule pointers, each module starting with a pointer to its
    assembly name."""
    names = set(image_names)
    needle = struct.pack("<Q", len(image_names))
    for section in image.data_sections():
        blob = image.data[section.offset : section.offset + section.size]
        pos = blob.find(needle)
        while pos >= 0:
            if pos % 8 == 0 and pos + 16 <= len(blob):
                array = image.decode_pointer(struct.unpack_from("<Q", blob, pos + 8)[0])
                modules = _read_modules(image, array, len(image_names), names)
                if modules is not None:
                    return modules, section.addr + pos - 120
            pos = blob.find(needle, pos + 8)
    raise Il2CppError("IL2CPP code registration (codeGenModules) not found in the binary")


def _read_modules(image: MachOImage, array: int, count: int, names: set[str]) -> dict[str, CodeGenModule] | None:
    if not image.is_mapped(array):
        return None
    modules: dict[str, CodeGenModule] = {}
    try:
        for i in range(count):
            module = image.pointer(array + 8 * i)
            name = image.cstring(image.pointer(module)) if image.is_mapped(module) else None
            if name is None or name not in names:
                return None
            modules[name] = CodeGenModule(name, image.u32(module + 8), image.pointer(module + 16))
    except Il2CppError:
        return None
    return modules


__all__ = [
    "METADATA_RELATIVE_PATH",
    "UNITY_FRAMEWORK_RELATIVE_PATH",
    "SUPPORTED_METADATA_VERSIONS",
    "_METADATA_SANITY",
    "_SECTIONS",
    "_SECTION_FORMATS",
    "_STRUCT_SIZES",
    "USAGE_KINDS",
    "_PRIMITIVES",
    "TypeDefinition",
    "MethodDefinition",
    "ImageDefinition",
    "Metadata",
    "MetadataRegistration",
    "CodeGenModule",
    "find_metadata_registration",
    "find_code_gen_modules",
    "_read_modules",
]
