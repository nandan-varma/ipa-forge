# SPDX-License-Identifier: GPL-3.0-or-later
"""Registry mapping patch-definition specs to concrete PatchOperation builders.

Adding a new operation type means adding a pydantic spec, its operation class,
and one entry here -- the loader no longer grows an isinstance chain.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ipa_forge.patch.base import PatchOperation
from ipa_forge.patch.binary import BinaryReplaceOp
from ipa_forge.patch.dylib import DylibInjectOp
from ipa_forge.patch.plist import PlistEditOp
from ipa_forge.patch.resource import ResourceAddOp, ResourceRemoveOp, ResourceReplaceOp
from ipa_forge.patch.schema import (
    BinaryReplaceSpec,
    DylibInjectSpec,
    PlistEditSpec,
    ResourceAddSpec,
    ResourceRemoveSpec,
    ResourceReplaceSpec,
)


def _binary(spec: Any) -> PatchOperation:
    return BinaryReplaceOp(
        op_id=spec.id,
        executable=spec.executable,
        pattern=spec.pattern,
        replacement=spec.replacement,
        expected_matches=spec.expected_matches,
        arch=spec.arch,
        note=spec.note,
        symbol=spec.symbol,
    )


def _resource_replace(spec: Any) -> PatchOperation:
    return ResourceReplaceOp(op_id=spec.id, path=spec.path, source=spec.source)


def _resource_add(spec: Any) -> PatchOperation:
    return ResourceAddOp(op_id=spec.id, path=spec.path, source=spec.source)


def _resource_remove(spec: Any) -> PatchOperation:
    return ResourceRemoveOp(op_id=spec.id, path=spec.path)


def _dylib(spec: Any) -> PatchOperation:
    return DylibInjectOp(
        op_id=spec.id,
        executable=spec.executable,
        install_name=spec.install_name,
        arch=spec.arch,
        load_command=spec.load_command,
    )


def _plist(spec: Any) -> PatchOperation:
    return PlistEditOp(op_id=spec.id, action=spec.action, key=spec.key, value=spec.value, path=spec.path)


OPERATION_BUILDERS: dict[type[Any], Callable[[Any], PatchOperation]] = {
    BinaryReplaceSpec: _binary,
    ResourceReplaceSpec: _resource_replace,
    ResourceAddSpec: _resource_add,
    ResourceRemoveSpec: _resource_remove,
    DylibInjectSpec: _dylib,
    PlistEditSpec: _plist,
}


def build_operation(spec: Any) -> PatchOperation:
    """Instantiate the PatchOperation for a validated patch spec."""
    builder = OPERATION_BUILDERS.get(type(spec))
    if builder is None:
        raise TypeError(f"unknown patch spec type: {spec!r}")
    return builder(spec)
