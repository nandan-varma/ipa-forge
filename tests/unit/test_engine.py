# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

from pathlib import Path

import pytest

from ipa_forge.bundle.ipa import extract_ipa, load_bundle
from ipa_forge.patch.base import PatchContext
from ipa_forge.patch.binary import BinaryReplaceOp
from ipa_forge.patch.engine import PatchConflictError, PatchValidationError, apply_all, plan_all
from ipa_forge.patch.resource import ResourceAddOp, ResourceRemoveOp, ResourceReplaceOp


def test_apply_all_raises_before_mutating_when_any_op_fails_dry_run(tmp_path: Path, fake_ipa: Path):
    app_path = extract_ipa(fake_ipa, tmp_path / "extract")
    bundle = load_bundle(app_path)
    ctx = PatchContext(bundle=bundle, patch_source_dir=tmp_path)

    good_op = ResourceReplaceOp(op_id="good", path="resource.txt", source="missing_source.txt")
    bad_op = BinaryReplaceOp(
        op_id="bad", executable="TestApp", pattern="DE AD BE EF", replacement="00 00 00 00", expected_matches=1
    )

    original_contents = (bundle.root / "resource.txt").read_bytes()

    with pytest.raises(PatchValidationError):
        apply_all([good_op, bad_op], ctx)

    # Nothing should have mutated -- the dry-run gate ran for both ops first.
    assert (bundle.root / "resource.txt").read_bytes() == original_contents


def test_apply_all_applies_resources_before_binary_patches(tmp_path: Path, fake_ipa: Path):
    app_path = extract_ipa(fake_ipa, tmp_path / "extract")
    bundle = load_bundle(app_path)

    source_dir = tmp_path / "sources"
    source_dir.mkdir()
    (source_dir / "new.txt").write_text("patched\n")

    ctx = PatchContext(bundle=bundle, patch_source_dir=source_dir)

    binary_data = (bundle.root / "TestApp").read_bytes()
    header_hex = " ".join(f"{b:02x}" for b in binary_data[:8])

    resource_op = ResourceReplaceOp(op_id="res", path="resource.txt", source="new.txt")
    binary_op = BinaryReplaceOp(
        op_id="bin", executable="TestApp", pattern=header_hex, replacement=header_hex, expected_matches=1
    )

    results = apply_all([binary_op, resource_op], ctx)  # declared out of order on purpose
    statuses = {r.op_id: r.status for r in results}
    assert statuses == {"res": "applied", "bin": "applied"}
    # Engine reorders: resource ops always applied before binary ops.
    assert [r.op_id for r in results] == ["res", "bin"]


def test_plan_rejects_overlapping_remove_and_add_without_mutating(tmp_path: Path, fake_ipa: Path):
    app_path = extract_ipa(fake_ipa, tmp_path / "extract")
    bundle = load_bundle(app_path)
    stale = bundle.root / "dir" / "stale.txt"
    stale.parent.mkdir()
    stale.write_text("stale")
    source = tmp_path / "new.txt"
    source.write_text("new")
    ctx = PatchContext(bundle=bundle, patch_source_dir=tmp_path)

    ops = [
        ResourceRemoveOp(op_id="remove-dir", path="dir"),
        ResourceAddOp(op_id="add-file", path="dir/new.txt", source="new.txt"),
    ]
    with pytest.raises(PatchConflictError, match="conflicting operations"):
        plan_all(ops, ctx)
    assert stale.read_text() == "stale"
    assert not (bundle.root / "dir" / "new.txt").exists()


def test_plan_rejects_two_adds_to_same_path(tmp_path: Path, fake_ipa: Path):
    app_path = extract_ipa(fake_ipa, tmp_path / "extract")
    bundle = load_bundle(app_path)
    source = tmp_path / "new.txt"
    source.write_text("new")
    ctx = PatchContext(bundle=bundle, patch_source_dir=tmp_path)
    ops = [
        ResourceAddOp(op_id="add-a", path="new.txt", source="new.txt"),
        ResourceAddOp(op_id="add-b", path="new.txt", source="new.txt"),
    ]
    with pytest.raises(PatchConflictError):
        plan_all(ops, ctx)
    assert not (bundle.root / "new.txt").exists()


def test_dry_run_and_applied_plans_share_operation_order_and_file_lists(tmp_path: Path):
    from ipa_forge.pipeline import run_pipeline

    fixtures = Path(__file__).resolve().parents[2] / "fixtures"
    ipa = fixtures / "synthetic_app.ipa"
    definition = fixtures / "patches" / "example.yaml"
    dry = run_pipeline(ipa, definition, "", [], tmp_path / "dry.ipa", dry_run=True)
    real = run_pipeline(ipa, definition, "", [], tmp_path / "real.ipa", no_sign=True)
    dry_ids = [p["id"] for p in dry.manifest.patches_applied]
    real_ids = [p["id"] for p in real.manifest.patches_applied]
    # The fixture declares binary_replace before resource_replace, but apply
    # order (and therefore manifest order) is resource -> binary.
    assert dry_ids == real_ids == ["swap-asset", "zero-marker-bytes"]
    assert dry.manifest.files_modified == real.manifest.files_modified
    assert dry.manifest.macho_modified == real.manifest.macho_modified == ["TestApp"]
    assert all(p["status"] == "dry_run_ok" for p in dry.manifest.patches_applied)
    assert dry.manifest.output_sha256 is None
    assert real.manifest.output_sha256


def test_registry_rejects_unknown_operation_spec():
    from ipa_forge.patch.registry import build_operation

    with pytest.raises(TypeError, match="unknown patch spec type"):
        build_operation(object())
