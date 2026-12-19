# SPDX-License-Identifier: GPL-3.0-or-later
"""Dylib load-command injection patch operation.

Assumes the dylib file is already present in the bundle (placed there by a
separate resource_add operation, or shipped in the original app) -- this
operation's only job is the Mach-O load-command edit itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from ipa_forge.machO.injector import (
    InjectionStatus,
    dry_run_inject_dylib,
    inject_dylib,
)
from ipa_forge.patch.base import ExecutableTargetError, PatchContext, PatchResult, resolve_executable_target


@dataclass
class DylibInjectOp:
    phase: ClassVar[int] = 2
    op_id: str
    executable: str
    install_name: str
    arch: str | None = None
    load_command: str = "LC_LOAD_DYLIB"

    def dry_run(self, ctx: PatchContext) -> PatchResult:
        try:
            target_path = resolve_executable_target(ctx, self.executable).path
        except ExecutableTargetError as e:
            return PatchResult(op_id=self.op_id, status="failed", message=str(e))
        result = dry_run_inject_dylib(target_path, self.install_name, arch=self.arch, load_command=self.load_command)
        if result.status == InjectionStatus.INJECTED:
            return PatchResult(
                op_id=self.op_id,
                status="dry_run_ok",
                message=result.message,
                files_touched=[target_path],
                macho_modified=True,
                category="modified",
            )
        if result.status == InjectionStatus.INJECTION_SKIPPED:
            return PatchResult(op_id=self.op_id, status="dry_run_ok", message=result.message)
        return PatchResult(op_id=self.op_id, status="failed", message=f"{result.status.value}: {result.message}")

    def apply(self, ctx: PatchContext) -> PatchResult:
        try:
            target_path = resolve_executable_target(ctx, self.executable).path
        except ExecutableTargetError as e:
            return PatchResult(op_id=self.op_id, status="failed", message=str(e))

        result = inject_dylib(target_path, self.install_name, arch=self.arch, load_command=self.load_command)

        if result.status == InjectionStatus.INJECTED:
            return PatchResult(
                op_id=self.op_id,
                status="applied",
                message=result.message,
                files_touched=[target_path],
                macho_modified=True,
                category="modified",
            )
        if result.status == InjectionStatus.INJECTION_SKIPPED:
            return PatchResult(op_id=self.op_id, status="skipped", message=result.message)
        # INJECTION_UNSUPPORTED and INJECTION_FAILED both mean the patch did not apply.
        return PatchResult(op_id=self.op_id, status="failed", message=f"{result.status.value}: {result.message}")
