# SPDX-License-Identifier: GPL-3.0-or-later
"""Pydantic schema for the external YAML/JSON patch-definition contract.

The core engine understands these operation *types* but never a specific
bundle id or byte pattern -- those only ever live in user-supplied definition
files.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ipa_forge.patch.version import compare_versions


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VersionExact(_StrictModel):
    exact: str = Field(min_length=1)

    @field_validator("exact")
    @classmethod
    def _exact_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("version must not be blank")
        return value


class VersionRange(_StrictModel):
    min: str | None = None
    max: str | None = None

    @field_validator("min", "max")
    @classmethod
    def _bound_not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("version bound must not be blank")
        return value

    @model_validator(mode="after")
    def _range_bounds(self) -> VersionRange:
        if self.min is None and self.max is None:
            raise ValueError("version range requires at least one of 'min' or 'max'")
        if self.min is not None and self.max is not None and compare_versions(self.min, self.max) >= 0:
            raise ValueError("version range 'min' must be less than 'max' (max is exclusive)")
        return self


class TargetSpec(_StrictModel):
    bundle_id: str = Field(min_length=1)
    version: VersionExact | VersionRange


class BinaryReplaceSpec(_StrictModel):
    type: Literal["binary_replace"]
    id: str = Field(min_length=1)
    executable: str = Field(min_length=1)
    pattern: str
    replacement: str
    expected_matches: int = Field(default=1, ge=0)
    arch: str | None = None
    note: str = ""
    """Why this patch exists. A byte window carries no meaning on its own, so
    without this the rationale lives only in a reviewer's head -- and the next
    version bump has nothing to port from. Copied into the manifest."""
    symbol: str | None = None
    """The function containing this window, when a disassembler named it.
    Recorded in the manifest; never used for matching."""

    @field_validator("arch")
    @classmethod
    def _arch_not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("arch must not be blank")
        return value


class ResourceReplaceSpec(_StrictModel):
    type: Literal["resource_replace"]
    id: str = Field(min_length=1)
    path: str = Field(min_length=1)
    source: str = Field(min_length=1)


class ResourceAddSpec(_StrictModel):
    type: Literal["resource_add"]
    id: str = Field(min_length=1)
    path: str = Field(min_length=1)
    source: str = Field(min_length=1)


class ResourceRemoveSpec(_StrictModel):
    type: Literal["resource_remove"]
    id: str = Field(min_length=1)
    path: str = Field(min_length=1)


class DylibInjectSpec(_StrictModel):
    type: Literal["dylib_inject"]
    id: str = Field(min_length=1)
    executable: str = Field(min_length=1)
    # The load path to add as an LC_LOAD_DYLIB/LC_LOAD_WEAK_DYLIB entry (e.g.
    # "@rpath/libFoo.dylib"), not a source file to copy in -- getting the
    # dylib itself into the bundle is a separate resource_add operation, so
    # this stays a single-responsibility Mach-O load-command edit.
    install_name: str = Field(min_length=1)
    arch: str | None = None
    load_command: Literal["LC_LOAD_DYLIB", "LC_LOAD_WEAK_DYLIB"] = "LC_LOAD_DYLIB"

    @field_validator("arch")
    @classmethod
    def _arch_not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("arch must not be blank")
        return value


class PlistEditSpec(_StrictModel):
    type: Literal["plist_edit"]
    id: str = Field(min_length=1)
    action: Literal["set", "remove"]
    key: str
    value: Any = None
    path: str = Field(default="Info.plist", min_length=1)

    @model_validator(mode="after")
    def _value_required_for_set(self) -> PlistEditSpec:
        if self.action == "set" and self.value is None:
            raise ValueError("plist_edit with action 'set' requires a non-null 'value'")
        return self


PatchSpec = Annotated[
    BinaryReplaceSpec | ResourceReplaceSpec | ResourceAddSpec | ResourceRemoveSpec | DylibInjectSpec | PlistEditSpec,
    Field(discriminator="type"),
]


class HookSpec(_StrictModel):
    """Declare a runtime hook the patch set relies on, so `forge` can verify
    it against the actual binary and catch silent no-ops on version drift."""

    class_name: str = Field(alias="class", min_length=1)
    selector: str = Field(min_length=1)
    kind: Literal["instance", "class"] = "instance"
    added: bool = False
    """True when the tweak adds the method itself (logos' %new) -- absence is
    expected and counts as a pass; presence in selrefs confirms the app calls it."""
    required: bool = False
    """Fail the run when this hook can't attach (missing class/selector or
    selector-only-elsewhere). Non-required hooks only warn."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class PatchDefinition(_StrictModel):
    target: TargetSpec
    patches: list[PatchSpec] = Field(
        min_length=1, description="At least one operation -- an empty definition is always a mistake."
    )
    hooks: list[HookSpec] | None = None
    """Runtime hook targets to verify against the binary before patching;
    catches silent hook no-ops when a new app version renames/removes classes."""

    @model_validator(mode="after")
    def _unique_patch_ids(self) -> PatchDefinition:
        seen: set[str] = set()
        for spec in self.patches:
            if spec.id in seen:
                raise ValueError(f"duplicate patch id '{spec.id}'")
            seen.add(spec.id)
        return self
