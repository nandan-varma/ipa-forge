# SPDX-License-Identifier: GPL-3.0-or-later
"""Method naming, metadata-usage slot decoding, and ARM64 cross-reference scanning."""

from __future__ import annotations

import bisect
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

from .errors import Il2CppError
from .image import MachOImage, Section
from .metadata import (
    _PRIMITIVES,
    USAGE_KINDS,
    Metadata,
    MetadataRegistration,
    find_code_gen_modules,
    find_metadata_registration,
)


@dataclass(frozen=True)
class Reference:
    site: int
    kind: str  # "string", "type", "method", "field"
    value: str


@dataclass(frozen=True)
class Call:
    site: int
    target: int
    tail: bool  # `b` rather than `bl`


@dataclass
class FunctionXrefs:
    address: int
    refs: list[Reference] = field(default_factory=list)
    calls: list[Call] = field(default_factory=list)


@dataclass
class Il2CppIndex:
    binary: str
    metadata_version: int
    method_names: dict[int, str]  # function address -> "Type.Method" (+ shared-body note)
    function_starts: list[int]
    functions: dict[int, FunctionXrefs]
    string_literal_count: int
    method_count: int

    def name_of(self, address: int) -> str:
        return self.method_names.get(address, f"sub_{address:x}")

    def find_methods(self, pattern: str) -> list[tuple[int, str]]:
        rx = re.compile(pattern)
        return sorted(((a, n) for a, n in self.method_names.items() if rx.search(n)), key=lambda x: x[1])

    def literal_users(self, pattern: str) -> dict[str, list[tuple[int, int]]]:
        """Matching string literals -> [(function address, load site)]."""
        rx = re.compile(pattern)
        out: dict[str, list[tuple[int, int]]] = {}
        for fn in self.functions.values():
            for ref in fn.refs:
                if ref.kind == "string" and rx.search(ref.value):
                    users = out.setdefault(ref.value, [])
                    if not users or users[-1][0] != fn.address:
                        users.append((fn.address, ref.site))
        return out

    def callers(self, targets: set[int]) -> list[tuple[int, Call]]:
        """[(calling function, call)] for direct calls into `targets`."""
        return [(fn.address, c) for fn in self.functions.values() for c in fn.calls if c.target in targets]


def build_index(binary_path: Path, metadata_path: Path) -> Il2CppIndex:
    metadata = Metadata(metadata_path.read_bytes())
    image = MachOImage(binary_path.read_bytes())
    registration = find_metadata_registration(image, len(metadata.type_definitions))
    modules, code_registration = find_code_gen_modules(image, [img.name for img in metadata.images])
    names = _Namer(image, metadata, registration)

    method_names: dict[int, str] = {}
    shared: dict[int, int] = {}
    for method in metadata.methods:
        img = metadata.image_of_type(method.declaring_type)
        module = modules.get(img.name) if img else None
        rid = method.token & 0xFFFFFF
        if module is None or not 1 <= rid <= module.method_pointer_count:
            continue
        slot = module.method_pointers + 8 * (rid - 1)
        # Assemblies without compiled bodies have a null or zero-filled table.
        address = image.pointer(slot) if image.is_mapped(slot) else 0
        if not address:
            continue  # abstract, extern or generic definition: no body
        if address in method_names:
            shared[address] = shared.get(address, 0) + 1
            continue
        method_names[address] = f"{names.type_name(method.declaring_type)}.{method.name}"
    for address, extra in shared.items():
        method_names[address] += f" (+{extra} sharing this body)"

    # Generic instantiations have no body in per-assembly methodPointers.
    # MetadataRegistration.genericMethodTable maps a MethodSpec index to an
    # index in CodeRegistration.genericMethodPointers (16-byte entries).
    generic_count = image.u32(code_registration + 16)
    generic_pointers = image.pointer(code_registration + 24)
    if registration.generic_method_table_count > 10_000_000:
        raise Il2CppError("generic method table is implausibly large")
    for i in range(registration.generic_method_table_count):
        if not image.is_mapped(registration.generic_method_table + 16 * i):
            break
        spec_index, pointer_index, _, _ = image.unpack("<4i", registration.generic_method_table + 16 * i)
        if not (0 <= spec_index < registration.method_specs_count and 0 <= pointer_index < generic_count):
            continue
        if not image.is_mapped(generic_pointers + 8 * pointer_index):
            continue
        address = image.pointer(generic_pointers + 8 * pointer_index)
        if not address or address in method_names:
            continue
        try:
            method_names[address] = names.method_spec(spec_index)
        except (Il2CppError, IndexError, struct.error):
            continue

    starts = sorted(set(image.function_starts) | set(method_names))
    slots = _usage_slots(image, metadata, registration)
    # Only sections holding IL2CPP method bodies: runtime/SDK code never
    # touches metadata usage slots, and skipping it halves the scan.
    code = [s for s in image.sections if s.is_code and any(s.addr <= a < s.addr + s.size for a in method_names)]
    functions = _scan_code(image, code, starts, slots, names)
    return Il2CppIndex(
        binary=binary_path.name,
        metadata_version=metadata.version,
        method_names=method_names,
        function_starts=starts,
        functions=functions,
        string_literal_count=len(metadata.string_literals),
        method_count=len(metadata.methods),
    )


class _Namer:
    """Render metadata indices (types, methods, fields, slots) as text."""

    def __init__(self, image: MachOImage, metadata: Metadata, registration: MetadataRegistration) -> None:
        self.image = image
        self.metadata = metadata
        self.registration = registration
        self._type_names: dict[int, str] = {}

    def type_name(self, index: int, depth: int = 0) -> str:
        if not 0 <= index < len(self.metadata.type_definitions):
            return f"type#{index}"
        cached = self._type_names.get(index)
        if cached is not None:
            return cached
        td = self.metadata.type_definitions[index]
        name = td.name
        if depth < 32 and td.declaring_type_index >= 0:
            outer = self._typedef_of_type(td.declaring_type_index)
            if outer is not None and outer != index:
                name = f"{self.type_name(outer, depth + 1)}.{name}"
        self._type_names[index] = name
        return name

    def _type_pointer(self, type_index: int) -> int | None:
        if not 0 <= type_index < self.registration.types_count:
            return None
        if not self.image.is_mapped(self.registration.types + 8 * type_index):
            return None
        try:
            return self.image.pointer(self.registration.types + 8 * type_index)
        except Il2CppError:
            return None

    def _typedef_of_type(self, type_index: int) -> int | None:
        ptr = self._type_pointer(type_index)
        if not ptr:
            return None
        try:
            data, bits = self.image.u64(ptr), self.image.u32(ptr + 8)
        except Il2CppError:
            return None
        kind = (bits >> 16) & 0xFF
        if kind in (0x11, 0x12):
            return data & 0xFFFFFFFF
        if kind == 0x15:  # generic instance: Il2CppGenericClass.type
            try:
                inner = self.image.pointer(self.image.decode_pointer(data))
                inner_kind = (self.image.u32(inner + 8) >> 16) & 0xFF
                return self.image.u64(inner) & 0xFFFFFFFF if inner_kind in (0x11, 0x12) else None
            except Il2CppError:
                return None
        return None

    def il2cpp_type(self, ptr: int, depth: int = 0) -> str:
        if not ptr or depth > 8:
            return "?"
        data, bits = self.image.u64(ptr), self.image.u32(ptr + 8)
        kind = (bits >> 16) & 0xFF
        if kind in (0x11, 0x12):
            index = data & 0xFFFFFFFF
            return self.type_name(index) if index < len(self.metadata.type_definitions) else f"type#{index}"
        if kind == 0x1D:
            return self.il2cpp_type(self.image.decode_pointer(data), depth + 1) + "[]"
        if kind == 0x0F:
            return self.il2cpp_type(self.image.decode_pointer(data), depth + 1) + "*"
        if kind == 0x14:  # Il2CppArrayType: element type first
            return self.il2cpp_type(self.image.pointer(self.image.decode_pointer(data)), depth + 1) + "[,]"
        if kind == 0x15:
            generic_class = self.image.decode_pointer(data)
            base = self.il2cpp_type(self.image.pointer(generic_class), depth + 1)
            return base + self.generic_inst(self.image.pointer(generic_class + 8), depth + 1)
        if kind in (0x13, 0x1E):
            index = data & 0xFFFFFFFF
            names = self.metadata.generic_parameter_names
            return names[index] if index < len(names) else f"T{index}"
        return _PRIMITIVES.get(kind, f"type{kind:#x}")

    def generic_inst(self, inst: int, depth: int = 0) -> str:
        if not inst:
            return ""
        argc, argv = self.image.u64(inst), self.image.pointer(inst + 8)
        if not 0 < argc < 32:
            return "<?>"
        args = [self.il2cpp_type(self.image.pointer(argv + 8 * i), depth) for i in range(argc)]
        return "<" + ", ".join(args) + ">"

    def method_def(self, index: int) -> str:
        if not 0 <= index < len(self.metadata.methods):
            raise Il2CppError(f"method index {index} is out of range")
        method = self.metadata.methods[index]
        return f"{self.type_name(method.declaring_type)}.{method.name}"

    def method_spec(self, index: int) -> str:
        reg = self.registration
        if not 0 <= index < reg.method_specs_count or not self.image.is_mapped(reg.method_specs + 12 * index):
            raise Il2CppError(f"method spec {index} is out of range")
        method_index, class_inst, method_inst = self.image.unpack("<3i", reg.method_specs + 12 * index)
        if not 0 <= method_index < len(self.metadata.methods):
            raise Il2CppError(f"method spec {index} names an invalid method")
        method = self.metadata.methods[method_index]
        owner = self.type_name(method.declaring_type)
        if class_inst >= 0:
            if not self.image.is_mapped(reg.generic_insts + 8 * class_inst):
                raise Il2CppError(f"method spec {index} names an invalid class generic instance")
            owner += self.generic_inst(self.image.pointer(reg.generic_insts + 8 * class_inst))
        suffix = ""
        if method_inst >= 0:
            if not self.image.is_mapped(reg.generic_insts + 8 * method_inst):
                raise Il2CppError(f"method spec {index} names an invalid method generic instance")
            suffix = self.generic_inst(self.image.pointer(reg.generic_insts + 8 * method_inst))
        return f"{owner}.{method.name}{suffix}"

    def field_ref(self, index: int) -> str:
        type_index, field_index = self.metadata.field_refs[index]
        typedef = self._typedef_of_type(type_index)
        if typedef is None:
            return f"field#{index}"
        td = self.metadata.type_definitions[typedef]
        names = self.metadata.field_names
        position = td.field_start + field_index
        field_name = names[position] if 0 <= position < len(names) else f"field{field_index}"
        return f"{self.type_name(typedef)}.{field_name}"

    def slot(self, kind: int, index: int) -> str:
        try:
            if kind == 5:
                return self.metadata.string_literals[index]
            if kind in (1, 2):
                return self.il2cpp_type(self._type_pointer(index) or 0)
            if kind == 3:
                return self.method_def(index)
            if kind == 6:
                return self.method_spec(index)
            return self.field_ref(index)
        except (Il2CppError, IndexError, struct.error):
            return f"{USAGE_KINDS[kind]}#{index}"


def decode_usage_token(value: int) -> tuple[int, int] | None:
    """Split an encoded metadata-usage slot value into (kind, index), or
    None when the value is not an unresolved usage token."""
    if value >> 32 or not value & 1:
        return None
    kind = value >> 29
    if kind not in USAGE_KINDS:
        return None
    return kind, (value & 0x1FFFFFFE) >> 1


def _usage_slots(
    image: MachOImage, metadata: Metadata, registration: MetadataRegistration
) -> dict[int, tuple[int, int]]:
    limits = {
        1: registration.types_count,
        2: registration.types_count,
        3: len(metadata.methods),
        4: len(metadata.field_refs),
        5: len(metadata.string_literals),
        6: registration.method_specs_count,
    }
    slots: dict[int, tuple[int, int]] = {}
    for section in image.data_sections():
        if section.offset >= len(image.data):
            continue
        raw = image.data[section.offset : section.offset + section.size]
        blob = raw[: len(raw) & ~7]
        for i, (value,) in enumerate(struct.iter_unpack("<Q", blob)):
            decoded = decode_usage_token(value)
            if decoded and decoded[1] < limits[decoded[0]]:
                slots[section.addr + 8 * i] = decoded
    return slots


_CALLER_SAVED = tuple(range(19)) + (30,)


def _scan_code(
    image: MachOImage,
    sections: list[Section],
    starts: list[int],
    slots: dict[int, tuple[int, int]],
    namer: _Namer,
) -> dict[int, FunctionXrefs]:
    """Walk code once, attributing slot loads and direct calls to the
    function (by LC_FUNCTION_STARTS) that contains them."""
    start_set = set(starts)
    rendered: dict[int, tuple[str, str]] = {}  # slot -> (kind, text); shared strings keep the index small
    functions: dict[int, FunctionXrefs] = {}

    for section in sections:
        if section.offset >= len(image.data):
            continue
        available = min(section.size, len(image.data) - section.offset)
        available -= available % 4
        words = struct.iter_unpack("<I", memoryview(image.data)[section.offset : section.offset + available])
        pos = bisect.bisect_right(starts, section.addr) - 1
        current = starts[pos] if pos >= 0 else section.addr
        next_start = starts[pos + 1] if pos + 1 < len(starts) else 1 << 64
        pages: dict[int, int] = {}
        fn: FunctionXrefs | None = None
        for k, (w,) in enumerate(words):
            pc = section.addr + 4 * k
            if pc >= next_start:
                pos = bisect.bisect_right(starts, pc) - 1
                current = starts[pos]
                next_start = starts[pos + 1] if pos + 1 < len(starts) else 1 << 64
                pages = {}
                fn = None
            if w & 0x9F000000 == 0x90000000:  # adrp
                imm = ((w >> 29) & 3) | (((w >> 5) & 0x7FFFF) << 2)
                if imm & (1 << 20):
                    imm -= 1 << 21
                pages[w & 31] = (pc & ~0xFFF) + (imm << 12)
                continue
            target = None
            if w & 0xFFC00000 == 0xF9400000:  # ldr xT, [xN, #imm12*8]
                base = pages.get((w >> 5) & 31)
                if base is not None:
                    target = base + ((w >> 10) & 0xFFF) * 8
                pages.pop(w & 31, None)
            elif w & 0xFFC00000 == 0x91000000:  # add xD, xN, #imm12
                base = pages.get((w >> 5) & 31)
                if base is not None:
                    target = base + ((w >> 10) & 0xFFF)
                pages.pop(w & 31, None)
            elif w & 0x7C000000 == 0x14000000:  # b / bl
                imm26 = w & 0x3FFFFFF
                if imm26 & 0x2000000:
                    imm26 -= 0x4000000
                dest = pc + imm26 * 4
                is_bl = bool(w & 0x80000000)
                if dest in start_set and (is_bl or not current <= dest < next_start):
                    if fn is None:
                        fn = functions.setdefault(current, FunctionXrefs(current))
                    fn.calls.append(Call(pc, dest, not is_bl))
                if is_bl:
                    for r in _CALLER_SAVED:
                        pages.pop(r, None)
                continue
            elif w & 0x1C000000 == 0x14000000:  # other branches write no register
                if w & 0xFFFFFC1F == 0xD63F0000:  # blr
                    for r in _CALLER_SAVED:
                        pages.pop(r, None)
                continue
            elif w & 0x0A000000 == 0x08000000:  # loads and stores
                if w & 0x00400000:  # L bit: loads write Rt (and Rt2 for pairs)
                    pages.pop(w & 31, None)
                    pages.pop((w >> 10) & 31, None)
                continue
            else:
                pages.pop(w & 31, None)
            if target is not None and target in slots:
                if fn is None:
                    fn = functions.setdefault(current, FunctionXrefs(current))
                described = rendered.get(target)
                if described is None:
                    kind, index = slots[target]
                    described = rendered[target] = (USAGE_KINDS[kind], namer.slot(kind, index))
                fn.refs.append(Reference(pc, *described))
    return functions


__all__ = [
    "Reference",
    "Call",
    "FunctionXrefs",
    "Il2CppIndex",
    "build_index",
    "_Namer",
    "decode_usage_token",
    "_usage_slots",
    "_scan_code",
    "_CALLER_SAVED",
]
