# SPDX-License-Identifier: GPL-3.0-or-later
"""Cross-references for Unity IL2CPP apps: which compiled methods load which
C# string literals, types, methods and fields, and who calls whom.

A Unity app ships its C# as AOT-compiled ARM64 in ``UnityFramework`` (or the
main executable on old Unity versions) plus ``Data/Managed/Metadata/
global-metadata.dat``. Since metadata v27 there is no usage table: every
method that touches metadata lazily initializes per-method *usage slots* in
``__DATA``, each holding an encoded token until first use --
``(kind << 29) | (index << 1) | 1`` with kind 1 TypeInfo, 2 Il2CppType,
3 MethodDef, 4 FieldRef, 5 StringLiteral, 6 MethodSpec. Code reaches a slot
with an ``adrp``+``ldr``/``add`` pair, so decoding the slots and matching
those pairs gives a literal/type/method -> caller index without running the
app. Direct ``bl``/``b`` targets give the call graph.

Method addresses come from the binary itself: the IL2CPP code registration's
per-assembly ``methodPointers`` arrays are indexed by each method's metadata
token, and ``LC_FUNCTION_STARTS`` bounds every function (including generic
instantiations and runtime helpers, which are reported as ``sub_<addr>``).
Names are whatever the metadata holds -- obfuscated builds keep obfuscated
names; Cpp2IL's ``diffable-cs`` output adds signatures and field offsets.

Scope, deliberately narrow: metadata v31 (Unity 2022.3) only, thin or fat
arm64. This decodes exactly five instruction forms (adrp, add/ldr immediate,
b, bl) to recover references -- it is not a disassembler; see the package
docstring. Register tracking is per-function and approximate, so a missing
reference is possible; a reported one points at a real slot load.
"""

from __future__ import annotations

from .errors import Il2CppError
from .image import MachOImage, Section, _arm64_slice, decode_function_starts
from .index import (
    _CALLER_SAVED,
    Call,
    FunctionXrefs,
    Il2CppIndex,
    Reference,
    _Namer,
    _scan_code,
    _usage_slots,
    build_index,
    decode_usage_token,
)
from .metadata import (
    _METADATA_SANITY,
    _PRIMITIVES,
    _SECTION_FORMATS,
    _SECTIONS,
    _STRUCT_SIZES,
    METADATA_RELATIVE_PATH,
    SUPPORTED_METADATA_VERSIONS,
    UNITY_FRAMEWORK_RELATIVE_PATH,
    USAGE_KINDS,
    CodeGenModule,
    ImageDefinition,
    Metadata,
    MetadataRegistration,
    MethodDefinition,
    TypeDefinition,
    _read_modules,
    find_code_gen_modules,
    find_metadata_registration,
)
from .service import cache_directory, clear_cache, find_il2cpp_files, index_for_app

__all__ = [
    "Il2CppError",
    "Il2CppIndex",
    "Metadata",
    "MachOImage",
    "Section",
    "TypeDefinition",
    "MethodDefinition",
    "ImageDefinition",
    "MetadataRegistration",
    "CodeGenModule",
    "Reference",
    "Call",
    "FunctionXrefs",
    "METADATA_RELATIVE_PATH",
    "UNITY_FRAMEWORK_RELATIVE_PATH",
    "SUPPORTED_METADATA_VERSIONS",
    "USAGE_KINDS",
    "build_index",
    "cache_directory",
    "clear_cache",
    "decode_function_starts",
    "decode_usage_token",
    "find_code_gen_modules",
    "find_il2cpp_files",
    "find_metadata_registration",
    "index_for_app",
    "_SECTIONS",
    "_SECTION_FORMATS",
    "_STRUCT_SIZES",
    "_METADATA_SANITY",
    "_PRIMITIVES",
    "_arm64_slice",
    "_scan_code",
    "_usage_slots",
    "_Namer",
    "_CALLER_SAVED",
    "_read_modules",
]
