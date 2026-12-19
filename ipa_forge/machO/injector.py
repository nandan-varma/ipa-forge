# SPDX-License-Identifier: GPL-3.0-or-later
"""LIEF-backed dylib load-command injection.

Modifies the target Mach-O's load commands only -- copying the dylib file
into the bundle (if it isn't already present) is a separate `resource_add`
patch operation, and re-signing (required because LIEF's rewrite invalidates
any existing code signature) happens later in the pipeline's signing stage.
Never silently continues past a load-command failure: every outcome maps to
one of the four explicit statuses below.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from pathlib import Path

import lief

from ipa_forge.machO.arch import (
    AmbiguousArchError,
    ArchNotFoundError,
    NotMachOError,
    arch_name,
    require_slice,
)


class InjectionStatus(enum.Enum):
    INJECTED = "INJECTED"
    INJECTION_SKIPPED = "INJECTION_SKIPPED"
    INJECTION_UNSUPPORTED = "INJECTION_UNSUPPORTED"
    INJECTION_FAILED = "INJECTION_FAILED"


@dataclass
class InjectionResult:
    status: InjectionStatus
    message: str = ""


_FACTORY_BY_LOAD_COMMAND = {
    "LC_LOAD_DYLIB": lief.MachO.DylibCommand.load_dylib,
    "LC_LOAD_WEAK_DYLIB": lief.MachO.DylibCommand.weak_lib,
}


def _select_slice(fat: lief.MachO.FatBinary, arch: str | None) -> lief.MachO.Binary:
    """Like machO.arch.load_macho, but keeps the FatBinary container so the
    caller can write it back whole -- writing an individually-selected slice
    directly (`binary.write(path)`) discards every *other* slice in a
    universal binary, silently corrupting it."""
    if len(fat) == 1:
        binary = require_slice(fat, 0)
        actual = arch_name(binary)
        if arch is not None and actual != arch:
            raise ArchNotFoundError(f"architecture '{arch}' not found; available: [{actual}]")
        return binary

    available = [arch_name(require_slice(fat, i)) for i in range(len(fat))]
    if arch is None:
        raise AmbiguousArchError(
            f"universal binary with architectures {available}; an explicit `arch:` selector is required"
        )
    for i in range(len(fat)):
        binary = require_slice(fat, i)
        if arch_name(binary) == arch:
            return binary
    raise ArchNotFoundError(f"architecture '{arch}' not found; available: {available}")


def _validate_load_name(dylib_install_name: str) -> InjectionResult | None:
    if not dylib_install_name or not dylib_install_name.strip():
        return InjectionResult(InjectionStatus.INJECTION_FAILED, "dylib install name must not be empty")
    if "\x00" in dylib_install_name:
        return InjectionResult(InjectionStatus.INJECTION_FAILED, "dylib install name contains a NUL byte")
    return None


def _prepare_injection(
    target_path: Path,
    dylib_install_name: str,
    arch: str | None,
    load_command: str,
) -> tuple[lief.MachO.FatBinary | None, lief.MachO.Binary | None, InjectionResult | None]:
    if load_command not in _FACTORY_BY_LOAD_COMMAND:
        return None, None, InjectionResult(InjectionStatus.INJECTION_FAILED, f"unknown load_command '{load_command}'")
    name_error = _validate_load_name(dylib_install_name)
    if name_error is not None:
        return None, None, name_error

    try:
        fat = lief.MachO.parse(str(target_path))
    except Exception as e:  # noqa: BLE001 -- LIEF raises broad/internal exception types on malformed input
        return None, None, InjectionResult(InjectionStatus.INJECTION_UNSUPPORTED, f"failed to parse {target_path}: {e}")
    if fat is None or len(fat) == 0:
        return (
            None,
            None,
            InjectionResult(InjectionStatus.INJECTION_UNSUPPORTED, f"{target_path} is not a valid Mach-O file"),
        )

    try:
        binary = _select_slice(fat, arch)
    except NotMachOError as e:
        return fat, None, InjectionResult(InjectionStatus.INJECTION_UNSUPPORTED, str(e))
    except (AmbiguousArchError, ArchNotFoundError) as e:
        return fat, None, InjectionResult(InjectionStatus.INJECTION_FAILED, str(e))
    return fat, binary, None


def _add_load_command(binary: lief.MachO.Binary, dylib_install_name: str, load_command: str) -> InjectionResult | None:
    if dylib_install_name in {lib.name for lib in binary.libraries}:
        return InjectionResult(InjectionStatus.INJECTION_SKIPPED, f"{dylib_install_name} is already loaded")
    try:
        command = _FACTORY_BY_LOAD_COMMAND[load_command](dylib_install_name)
        if binary.add(command) is None:
            return InjectionResult(InjectionStatus.INJECTION_FAILED, "LIEF failed to add the load command")
    except Exception as e:  # noqa: BLE001 -- LIEF raises broad/internal exception types on malformed input
        return InjectionResult(InjectionStatus.INJECTION_FAILED, f"LIEF injection failed: {e}")
    return None


def dry_run_inject_dylib(
    target_path: Path,
    dylib_install_name: str,
    arch: str | None = None,
    load_command: str = "LC_LOAD_DYLIB",
) -> InjectionResult:
    """Validate that `inject_dylib` can apply, without writing the target."""
    fat, binary, error = _prepare_injection(target_path, dylib_install_name, arch, load_command)
    if error is not None:
        return error
    assert fat is not None and binary is not None
    add_error = _add_load_command(binary, dylib_install_name, load_command)
    if add_error is not None:
        return add_error
    return InjectionResult(InjectionStatus.INJECTED, f"would add {load_command} {dylib_install_name}")


def inject_dylib(
    target_path: Path,
    dylib_install_name: str,
    arch: str | None = None,
    load_command: str = "LC_LOAD_DYLIB",
) -> InjectionResult:
    fat, binary, error = _prepare_injection(target_path, dylib_install_name, arch, load_command)
    if error is not None:
        return error
    assert fat is not None and binary is not None
    add_error = _add_load_command(binary, dylib_install_name, load_command)
    if add_error is not None:
        return add_error
    try:
        fat.write(str(target_path))
    except Exception as e:  # noqa: BLE001 -- LIEF raises broad/internal exception types on malformed input
        return InjectionResult(InjectionStatus.INJECTION_FAILED, f"LIEF injection failed: {e}")

    return InjectionResult(InjectionStatus.INJECTED, f"added {load_command} {dylib_install_name}")
