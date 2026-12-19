# SPDX-License-Identifier: GPL-3.0-or-later
"""Loads patch-definition YAML/JSON files and builds concrete PatchOperation instances."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import ValidationError

from ipa_forge.errors import IpaForgeError
from ipa_forge.patch.base import PatchOperation
from ipa_forge.patch.registry import build_operation
from ipa_forge.patch.schema import PatchDefinition


class PatchLoadError(IpaForgeError):
    """Raised when the patch-definition file cannot be read, parsed as YAML, or validated."""


class _UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that rejects duplicate mapping keys instead of silently
    letting the last one win (common YAML definition mistake)."""


def _construct_unique_mapping(
    loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False
) -> dict[object, object]:
    mapping: dict[object, object] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in mapping
        except TypeError as e:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping", node.start_mark, "found an unhashable key", key_node.start_mark
            ) from e
        if duplicate:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"found duplicate key {key!r}",
                key_node.start_mark,
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping)


def _validation_error_details(error: ValidationError) -> str:
    """Compact single-line summary of a pydantic ValidationError."""
    return "; ".join(f"{'.'.join(map(str, err['loc'])) or '<root>'}: {err['msg']}" for err in error.errors())


def load_patch_definition(path: Path) -> PatchDefinition:
    try:
        with open(path, encoding="utf-8") as f:
            raw = yaml.load(f, Loader=_UniqueKeyLoader)
    except (OSError, UnicodeError) as e:
        raise PatchLoadError(f"cannot read patch definition '{path}': {e}") from e
    except yaml.YAMLError as e:
        raise PatchLoadError(f"patch definition '{path}' is not valid YAML: {e}") from e
    try:
        return PatchDefinition.model_validate(raw)
    except ValidationError as e:
        # Surface schema violations as a single-line actionable error rather
        # than letting pydantic's multi-line ValidationError escape as a
        # traceback.
        raise PatchLoadError(f"patch definition '{path}' is invalid: {_validation_error_details(e)}") from e


def build_operations(definition: PatchDefinition) -> list[PatchOperation]:
    return [build_operation(spec) for spec in definition.patches]
