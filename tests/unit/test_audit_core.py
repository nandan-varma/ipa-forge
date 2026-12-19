# SPDX-License-Identifier: GPL-3.0-or-later
"""Regression tests for audit findings in bundle/patch/IO/CLI layers."""

from __future__ import annotations

import json
import plistlib
import stat
import zipfile
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ipa_forge.bundle.ipa import load_bundle, repack_ipa
from ipa_forge.bundle.models import AppBundle, MachOTarget
from ipa_forge.bundle.plist import PlistError, write_plist
from ipa_forge.bundle.rename import rename_bundle_ids
from ipa_forge.cli.main import app as cli_app
from ipa_forge.manifest import sha256_of
from ipa_forge.patch.base import PatchContext
from ipa_forge.patch.binary import BinaryReplaceOp
from ipa_forge.patch.dylib import DylibInjectOp
from ipa_forge.patch.paths import BundlePathError, resolve_bundle_path, resolve_bundle_path_for_removal
from ipa_forge.patch.resource import ResourceRemoveOp
from ipa_forge.validators.bundle_validator import BundleValidationError, validate_bundle
from ipa_forge.validators.ipa_validator import IpaValidationError, validate_ipa_structure
from ipa_forge.verify_output import verify_output

runner = CliRunner()


def _app_with_plist(tmp_path: Path, name: str, info: dict) -> Path:
    app = tmp_path / "Payload" / name
    app.mkdir(parents=True)
    write_plist(app / "Info.plist", info)
    return app


def test_load_bundle_missing_identifier_is_plist_error(tmp_path: Path) -> None:
    app = _app_with_plist(tmp_path, "Test.app", {"CFBundleExecutable": "Test"})
    (app / "Test").write_bytes(b"\xcf\xfa\xed\xfe")
    with pytest.raises(PlistError, match="CFBundleIdentifier"):
        load_bundle(app)


def test_validate_bundle_rejects_non_string_metadata(tmp_path: Path) -> None:
    bundle = AppBundle(
        root=tmp_path / "Payload" / "App.app",
        extraction_root=tmp_path,
        info_plist={"CFBundleIdentifier": 123, "CFBundleExecutable": "App"},
        bundle_id="x",
        version="1",
        build="1",
    )
    with pytest.raises(BundleValidationError):
        validate_bundle(bundle)


def test_rename_handles_malformed_nested_extension_dict(tmp_path: Path) -> None:
    app = _app_with_plist(tmp_path, "App.app", {"CFBundleIdentifier": "com.example.app", "NSExtension": "bad"})
    ext = _app_with_plist(
        tmp_path,
        "App.app/PlugIns/W.appex",
        {
            "CFBundleIdentifier": "com.example.app.W",
            "NSExtension": {"NSExtensionAttributes": "bad"},
        },
    )
    changed = rename_bundle_ids(app, "com.example.app", "com.example.app.TEAM")
    assert len(changed) == 2
    assert plistlib.loads((ext / "Info.plist").read_bytes())["CFBundleIdentifier"] == "com.example.app.TEAM.W"


def test_inventory_nested_dylibs_and_helpers_keep_their_own_kind(tmp_path: Path, compiled_macho_binary: Path) -> None:
    app = tmp_path / "Payload" / "Test.app"
    app.mkdir(parents=True)
    (app / "Test").write_bytes(compiled_macho_binary.read_bytes())
    appex = app / "PlugIns" / "Widget.appex"
    appex.mkdir(parents=True)
    write_plist(appex / "Info.plist", {"CFBundleIdentifier": "com.example.widget", "CFBundleExecutable": "Widget"})
    (appex / "Widget").write_bytes(compiled_macho_binary.read_bytes())
    (appex / "libNested.dylib").write_bytes(compiled_macho_binary.read_bytes())
    framework = app / "Frameworks" / "Foo.framework"
    framework.mkdir(parents=True)
    write_plist(framework / "Info.plist", {"CFBundleIdentifier": "com.example.foo", "CFBundleExecutable": "Foo"})
    (framework / "Foo").write_bytes(compiled_macho_binary.read_bytes())
    (framework / "libHelp.dylib").write_bytes(compiled_macho_binary.read_bytes())
    write_plist(
        app / "Info.plist",
        {"CFBundleIdentifier": "com.example.test", "CFBundleExecutable": "Test"},
    )
    bundle = load_bundle(app)
    by_rel = {t.bundle_relative.split("Test.app/", 1)[1]: t for t in bundle.executables}
    assert by_rel["PlugIns/Widget.appex/Widget"].kind == "appex"
    assert by_rel["PlugIns/Widget.appex/libNested.dylib"].kind == "dylib"
    assert by_rel["Frameworks/Foo.framework/Foo"].kind == "framework"
    assert by_rel["Frameworks/Foo.framework/libHelp.dylib"].kind == "dylib"


def test_bundle_executable_paths_uses_target_path_outside_payload_layout(
    tmp_path: Path, compiled_macho_binary: Path
) -> None:
    from ipa_forge.machO.detect import bundle_executable_paths

    app = tmp_path / "Elsewhere" / "Test.app"
    fw = app / "Frameworks" / "Foo.framework"
    fw.mkdir(parents=True)
    write_plist(app / "Info.plist", {"CFBundleIdentifier": "com.example.t", "CFBundleExecutable": "Test"})
    write_plist(fw / "Info.plist", {"CFBundleExecutable": "Foo"})
    (app / "Test").write_bytes(compiled_macho_binary.read_bytes())
    (fw / "Foo").write_bytes(compiled_macho_binary.read_bytes())
    bundle = load_bundle(app)
    paths = bundle_executable_paths(bundle)
    assert fw / "Foo" in paths


def test_paths_reject_root_traversal_and_removal_symlink(tmp_path: Path) -> None:
    app = tmp_path / "app"
    app.mkdir()
    target = app / "keep.txt"
    target.write_text("keep")
    for bad in ("", ".", "../outside", "/abs"):
        with pytest.raises(BundlePathError):
            resolve_bundle_path(app, bad)
        with pytest.raises(BundlePathError):
            resolve_bundle_path_for_removal(app, bad)
    link = app / "link"
    link.symlink_to(target)
    ctx = PatchContext(
        bundle=AppBundle(root=app, extraction_root=tmp_path, info_plist={}, bundle_id="x", version="1", build="1"),
        patch_source_dir=tmp_path,
    )
    result = ResourceRemoveOp("rm", "link").apply(ctx)
    assert result.status == "applied"
    assert not link.exists() and target.read_text() == "keep"


def test_ipa_validator_rejects_traversal_symlink_and_file_app(tmp_path: Path) -> None:
    traversal = tmp_path / "traversal.ipa"
    with zipfile.ZipFile(traversal, "w") as z:
        z.writestr("Payload/App.app/Info.plist", "x")
        z.writestr("Payload/../evil", "x")
    with pytest.raises(IpaValidationError, match="unsafe"):
        validate_ipa_structure(traversal)

    symlink = tmp_path / "symlink.ipa"
    with zipfile.ZipFile(symlink, "w") as z:
        z.writestr("Payload/App.app/Info.plist", "x")
        info = zipfile.ZipInfo("Payload/App.app/link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        z.writestr(info, "/etc/passwd")
    with pytest.raises(IpaValidationError, match="absolute target"):
        validate_ipa_structure(symlink)

    file_app = tmp_path / "fileapp.ipa"
    with zipfile.ZipFile(file_app, "w") as z:
        z.writestr("Payload/Foo.app", "not a directory")
    with pytest.raises(IpaValidationError, match="No Payload"):
        validate_ipa_structure(file_app)


def test_repack_failure_preserves_previous_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    extraction = tmp_path / "extract"
    (extraction / "Payload" / "App.app").mkdir(parents=True)
    (extraction / "Payload" / "App.app" / "Info.plist").write_text("x")
    out = tmp_path / "out.ipa"
    out.write_bytes(b"old-good-output")

    def boom(*args, **kwargs):
        raise OSError("zip failed")

    monkeypatch.setattr("ipa_forge.bundle.ipa._run_archive_command", boom)
    with pytest.raises(OSError, match="zip failed"):
        repack_ipa(extraction, out)
    assert out.read_bytes() == b"old-good-output"


def test_binary_and_dylib_reject_ambiguous_targets(tmp_path: Path) -> None:
    root = tmp_path / "Payload" / "App.app"
    (root / "Frameworks" / "A").mkdir(parents=True)
    (root / "Frameworks" / "B").mkdir(parents=True)
    a = root / "Frameworks" / "A" / "Dup"
    b = root / "Frameworks" / "B" / "Dup"
    a.write_bytes(b"x")
    b.write_bytes(b"x")
    targets = [
        MachOTarget(path=a, bundle_relative="Payload/App.app/Frameworks/A/Dup", kind="framework", depth=3),
        MachOTarget(path=b, bundle_relative="Payload/App.app/Frameworks/B/Dup", kind="framework", depth=3),
    ]
    bundle = AppBundle(root=root, extraction_root=tmp_path, info_plist={}, bundle_id="x", version="1", build="1")
    bundle.executables = targets
    ctx = PatchContext(bundle=bundle, patch_source_dir=tmp_path)
    res = BinaryReplaceOp("b", "Dup", "00", "00").dry_run(ctx)
    assert res.status == "failed" and "ambiguous" in res.message
    res2 = DylibInjectOp("d", "Dup", "@rpath/x.dylib").dry_run(ctx)
    assert res2.status == "failed" and "ambiguous" in res2.message


def test_dylib_dry_run_validates_non_macho_and_empty_name(tmp_path: Path, compiled_macho_binary: Path) -> None:
    root = tmp_path / "Payload" / "App.app"
    root.mkdir(parents=True)
    bad = root / "App"
    bad.write_bytes(b"not macho")
    bundle = AppBundle(root=root, extraction_root=tmp_path, info_plist={}, bundle_id="x", version="1", build="1")
    bundle.executables = [MachOTarget(bad, "Payload/App.app/App", "main", 1)]
    ctx = PatchContext(bundle=bundle, patch_source_dir=tmp_path)
    assert DylibInjectOp("d", "App", "@rpath/x.dylib").dry_run(ctx).status == "failed"
    good = root / "Good"
    good.write_bytes(compiled_macho_binary.read_bytes())
    bundle.executables = [MachOTarget(good, "Payload/App.app/Good", "main", 1)]
    assert DylibInjectOp("d", "Good", "").dry_run(ctx).status == "failed"
    good_res = DylibInjectOp("d", "Good", "@rpath/x.dylib").dry_run(ctx)
    assert good_res.status == "dry_run_ok"


def test_verify_output_rejects_bogus_manifest_and_allows_nested_app_paths(tmp_path: Path) -> None:
    base = tmp_path / "base.ipa"
    out = tmp_path / "out.ipa"
    with zipfile.ZipFile(base, "w") as z:
        z.writestr("Payload/App.app/Info.plist", "x")
        z.writestr("Payload/App.app/App", "a")
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("Payload/App.app/Info.plist", "x")
        z.writestr("Payload/App.app/App", "a")
    bogus = tmp_path / "bogus.json"
    bogus.write_text(json.dumps({"input_sha256": sha256_of(base), "files_added": ["missing.txt"]}))
    with pytest.raises(ValueError, match="absent"):
        verify_output(base, out, bogus)

    nested_out = tmp_path / "nested.ipa"
    with zipfile.ZipFile(nested_out, "w") as z:
        z.writestr("Payload/App.app/Info.plist", "x")
        z.writestr("Payload/App.app/App", "a")
        z.writestr("Payload/App.app/Watch/Watch.app/Info.plist", "w")
    nested_manifest = tmp_path / "nested.json"
    nested_manifest.write_text(
        json.dumps(
            {
                "input_sha256": sha256_of(base),
                "output_sha256": sha256_of(nested_out),
                "files_added": ["Watch/Watch.app/Info.plist"],
            }
        )
    )
    verify_output(base, nested_out, nested_manifest)

    traversal_manifest = tmp_path / "traversal.json"
    traversal_manifest.write_text(
        json.dumps({"input_sha256": sha256_of(base), "files_added": ["Payload/App.app/../evil"]})
    )
    with pytest.raises(ValueError, match="invalid manifest file path"):
        verify_output(base, out, traversal_manifest)


def test_cli_export_source_invalid_ipa_is_clean(tmp_path: Path) -> None:
    bad = tmp_path / "bad.ipa"
    bad.write_bytes(b"not a zip")
    result = runner.invoke(
        cli_app,
        ["export-source", "--ipa", str(bad), "--download-url", "https://x/a.ipa", "--output", str(tmp_path / "s.json")],
    )
    assert result.exit_code == 1
    assert "error:" in result.stderr and "Traceback" not in result.output


def test_cli_analysis_strings_invalid_regex_is_clean(fake_ipa: Path) -> None:
    result = runner.invoke(cli_app, ["analysis", "strings", "--ipa", str(fake_ipa), "--search", "["])
    assert result.exit_code == 1
    assert "invalid regex" in result.stderr and "Traceback" not in result.output


def test_pipeline_dry_run_nonmatching_definition_with_required_hooks_warns(tmp_path: Path) -> None:
    import warnings

    from ipa_forge.pipeline import run_pipeline

    definition = tmp_path / "wrong.yaml"
    definition.write_text(
        "target:\n"
        "  bundle_id: com.other.app\n"
        "  version: { exact: '1.0' }\n"
        "patches:\n"
        "  - {type: plist_edit, id: p, action: set, key: X, value: '1'}\n"
        "hooks:\n"
        "  - {class: MissingClass, selector: 'missing:', required: true}\n"
    )
    fixture = Path(__file__).parents[2] / "fixtures" / "synthetic_app.ipa"
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = run_pipeline(fixture, definition, "", [], tmp_path / "out.ipa", dry_run=True)
    assert result.output_path is None
    assert len(result.manifest.patches_applied) == 0
    assert any("matches 0 patch operations" in str(w.message) for w in caught)


def test_strip_existing_signatures_removes_seals_and_profiles(tmp_path: Path) -> None:
    from ipa_forge.pipeline import _strip_existing_signatures

    app = tmp_path / "App.app"
    seal = app / "_CodeSignature"
    seal.mkdir(parents=True)
    (seal / "CodeResources").write_text("seal")
    (app / "embedded.mobileprovision").write_text("profile")
    nested = app / "PlugIns" / "W.appex"
    nested.mkdir(parents=True)
    (nested / "embedded.mobileprovision").write_text("profile")
    _strip_existing_signatures(app)
    assert not seal.exists() and not (app / "embedded.mobileprovision").exists()
    assert not (nested / "embedded.mobileprovision").exists()


def test_cache_command_counts_and_clears_il2cpp_cache(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FORGE_CACHE_DIR", str(tmp_path))
    (tmp_path / "objc").mkdir()
    (tmp_path / "il2cpp").mkdir()
    (tmp_path / "objc" / "a.pickle").write_bytes(b"x")
    (tmp_path / "il2cpp" / "b.pickle").write_bytes(b"y")
    result = runner.invoke(cli_app, ["cache", "--json"])
    data = json.loads(result.stdout)
    assert data["entries"] == 2 and data["il2cpp_entries"] == 1
    result = runner.invoke(cli_app, ["cache", "--clear", "--json"])
    assert json.loads(result.stdout)["removed"] == 2
    assert not list(tmp_path.rglob("*.pickle"))
