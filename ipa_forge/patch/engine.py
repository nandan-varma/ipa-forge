# SPDX-License-Identifier: GPL-3.0-or-later
"""Dry-run planning + ordered apply for a resolved set of patch operations.

A plan validates every operation in canonical apply order and checks for
obviously conflicting filesystem mutations before anything is modified.
Dry-run manifests and apply both use the same plan order, so operation order
is deterministic across commands.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ipa_forge.errors import IpaForgeError
from ipa_forge.patch.base import PatchContext, PatchOperation, PatchResult


class PatchValidationError(IpaForgeError):
    def __init__(self, results: list[PatchResult]):
        self.results = results
        failures = "; ".join(f"{r.op_id}: {r.message}" for r in results if r.status == "failed")
        super().__init__(f"patch dry-run validation failed: {failures}")


class PatchConflictError(IpaForgeError):
    """Raised when two operations in a plan make incompatible path changes."""


@dataclass(frozen=True)
class PlannedOperation:
    op: PatchOperation
    dry_result: PatchResult


@dataclass
class PatchPlan:
    entries: list[PlannedOperation]

    def results(self) -> list[PatchResult]:
        return [entry.dry_result for entry in self.entries]


def order_operations(ops: list[PatchOperation]) -> list[PatchOperation]:
    """Return operations in deterministic execution order."""
    return sorted(ops, key=lambda op: op.phase)


def dry_run_all(ops: list[PatchOperation], ctx: PatchContext) -> list[PatchResult]:
    return [op.dry_run(ctx) for op in order_operations(ops)]


def _paths_overlap(left: Path, right: Path) -> bool:
    if left == right:
        return True
    return left in right.parents or right in left.parents


def _validate_plan_conflicts(entries: list[PlannedOperation]) -> None:
    touched: list[tuple[PlannedOperation, Path, str]] = []
    for entry in entries:
        category = entry.dry_result.category
        if category is None:
            continue
        for path in entry.dry_result.files_touched:
            touched.append((entry, path.resolve(), category))
    for index, (left_entry, left_path, left_category) in enumerate(touched):
        for right_entry, right_path, right_category in touched[index + 1 :]:
            if left_entry.op.op_id == right_entry.op.op_id:
                continue
            if not _paths_overlap(left_path, right_path):
                continue
            conflict = (
                ("removed" in (left_category, right_category))
                or (left_category == "added" and right_category == "added")
                or (left_category == "added" and right_category == "modified")
                or (left_category == "modified" and right_category == "added")
            )
            if conflict:
                raise PatchConflictError(
                    f"conflicting operations '{left_entry.op.op_id}' ({left_category} {left_path}) and "
                    f"'{right_entry.op.op_id}' ({right_category} {right_path})"
                )


def plan_all(ops: list[PatchOperation], ctx: PatchContext) -> PatchPlan:
    """Validate all operations in apply order and return an executable plan.

    Raises PatchValidationError when any operation fails dry-run and
    PatchConflictError for overlapping add/remove/modify plans.
    """
    ordered = order_operations(ops)
    entries = [PlannedOperation(op=op, dry_result=op.dry_run(ctx)) for op in ordered]
    if any(entry.dry_result.status != "dry_run_ok" for entry in entries):
        raise PatchValidationError([entry.dry_result for entry in entries])
    _validate_plan_conflicts(entries)
    return PatchPlan(entries=entries)


def apply_plan(plan: PatchPlan, ctx: PatchContext) -> list[PatchResult]:
    """Apply operations in the exact order they were planned."""
    return [entry.op.apply(ctx) for entry in plan.entries]


def apply_all(ops: list[PatchOperation], ctx: PatchContext) -> list[PatchResult]:
    """Plan, validate, and apply all operations."""
    return apply_plan(plan_all(ops, ctx), ctx)
