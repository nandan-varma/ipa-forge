# SPDX-License-Identifier: GPL-3.0-or-later
"""Regression tests for IL2CPP, Objective-C/hook analysis, and scripts hooks."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ipa_forge.analysis import il2cpp
from ipa_forge.cli.main import app as cli_app
from ipa_forge.hooks.scan import scan_hook_sources
from ipa_forge.hooks.verify import HookDecl, verify_hooks
from ipa_forge.machO.objc import MachOAnalysis, MachOCategory, MachOClass

runner = CliRunner()


def _metadata_with_generic_parameter() -> bytes:
    data = bytearray(0x300)
    struct.pack_into("<2I", data, 0, 0xFAB11BAF, 31)
    for i in range(len(il2cpp._SECTIONS)):
        struct.pack_into("<2i", data, 8 + 8 * i, 0x200, 0)
    # strings section at 0x180 (32 bytes) containing "Foo"
    struct.pack_into("<2i", data, 8 + 8 * il2cpp._SECTIONS.index("strings"), 0x180, 32)
    data[0x180:0x184] = b"Foo\x00"
    # one 16-byte Il2CppGenericParameter: owner/name/constraintsStart/Count/num/flags
    struct.pack_into("<2i2h2H", data, 0x1A0, 0, 0, 0, 0, 0, 0)
    idx = il2cpp._SECTIONS.index("generic_parameters")
    struct.pack_into("<2i", data, 8 + 8 * idx, 0x1A0, 16)
    return bytes(data)


def test_il2cpp_metadata_accepts_nonempty_generic_parameters() -> None:
    metadata = il2cpp.Metadata(_metadata_with_generic_parameter())
    assert metadata.generic_parameter_names == ["Foo"]


def test_il2cpp_metadata_rejects_wrong_generic_parameter_layout() -> None:
    data = bytearray(_metadata_with_generic_parameter())
    idx = il2cpp._SECTIONS.index("generic_parameters")
    struct.pack_into("<2i", data, 8 + 8 * idx, 0x1A0, 15)
    with pytest.raises(il2cpp.Il2CppError, match="generic_parameters"):
        il2cpp.Metadata(bytes(data))


def test_il2cpp_metadata_bounds_strings_and_sections() -> None:
    data = bytearray(_metadata_with_generic_parameter())
    struct.pack_into("<2i", data, 8 + 8 * il2cpp._SECTIONS.index("strings"), 0x180, 32)
    data[0x180:0x184] = b"Foo\x00"
    metadata = il2cpp.Metadata(bytes(data))
    with pytest.raises(il2cpp.Il2CppError, match="out of range"):
        metadata.string(100)
    bad = bytearray(data)
    struct.pack_into("<2i", bad, 8 + 8 * il2cpp._SECTIONS.index("strings"), 0x900, 4)
    with pytest.raises(il2cpp.Il2CppError, match="outside"):
        il2cpp.Metadata(bytes(bad))


def test_il2cpp_macho_malformed_header_and_load_command() -> None:
    with pytest.raises(il2cpp.Il2CppError, match="truncated"):
        il2cpp.MachOImage(b"\xcf\xfa\xed\xfe")
    data = bytearray(0x80)
    struct.pack_into("<8I", data, 0, 0xFEEDFACF, 0x0100000C, 0, 2, 1, 8, 0, 0)
    struct.pack_into("<2I", data, 32, 0x19, 0)  # cmdsize == 0 must not hang
    with pytest.raises(il2cpp.Il2CppError, match="invalid size"):
        il2cpp.MachOImage(bytes(data))
    with pytest.raises(il2cpp.Il2CppError, match="outside"):
        il2cpp.decode_function_starts(b"\x00", 0, 4, 0x1000)


def test_il2cpp_macho_rejects_arm64e_slice() -> None:
    data = bytearray(0x40)
    struct.pack_into("<8I", data, 0, 0xFEEDFACF, 0x0100000C, 2, 2, 0, 0, 0, 0)
    with pytest.raises(il2cpp.Il2CppError, match="arm64e"):
        il2cpp.MachOImage(bytes(data))


def _analysis_with_category() -> MachOAnalysis:
    return MachOAnalysis(
        classes={"Foo": MachOClass(name="Foo", inst={}, cls={})},
        classnames={"Foo"},
        selectors={"fromCategory:"},
        methnames={"fromCategory:"},
        main_executable=None,
        categories=[MachOCategory(name="Extras", class_name="Foo", inst={"fromCategory:": "v16@0:8"})],
    )


def test_category_method_counts_as_ok_with_encoding() -> None:
    results = verify_hooks(_analysis_with_category(), [HookDecl("Foo", "fromCategory:")])
    assert results[0].status == "ok" and results[0].ok
    assert results[0].encoding == "v16@0:8"


def test_underscore_class_is_not_treated_as_system() -> None:
    analysis = MachOAnalysis(classes={}, classnames=set(), selectors={"bar"}, methnames=set(), main_executable=None)
    result = verify_hooks(analysis, [HookDecl("_PrivateAppClass", "bar")])[0]
    assert result.status == "missing-class" and result.blocking


def test_added_hook_requires_existing_class() -> None:
    analysis = MachOAnalysis(
        classes={}, classnames=set(), selectors={"newMethod"}, methnames=set(), main_executable=None
    )
    result = verify_hooks(analysis, [HookDecl("MissingClass", "newMethod", added=True)])[0]
    assert result.status == "missing-class" and result.blocking


def test_scanner_recursive_mm_and_ignores_comments(tmp_path: Path) -> None:
    src = tmp_path / "src"
    sub = src / "nested"
    sub.mkdir(parents=True)
    (sub / "tweak.mm").write_text(
        '// demoHookInstance(NSClassFromString(@"Ignored"), @selector(commented), nil);\n'
        'static void f(void) { demoHookInstance(NSClassFromString(@"Real"), @selector(go:), ^void(id self){}); }\n'
    )
    decls = scan_hook_sources(src)
    assert [(d.class_name, d.selector) for d in decls] == [("Real", "go:")]


def test_cli_hooks_manifest_inplace_preserves_other_keys_and_handles_leading_hooks(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.m").write_text(
        'static void f(void) { demoHookInstance(NSClassFromString(@"Bar"), @selector(baz:), nil); }\n'
    )
    definition = tmp_path / "def.yaml"
    definition.write_text(
        "hooks:\n"
        "  - {class: Old, selector: old}\n"
        "target:\n"
        "  bundle_id: com.x\n"
        '  version: { exact: "1" }\n'
        "patches:\n"
        "  - {type: resource_remove, id: r, path: x}\n"
    )
    result = runner.invoke(cli_app, ["hooks", "manifest", "--dir", str(src), "--inplace", str(definition)])
    assert result.exit_code == 0, result.output
    text = definition.read_text()
    assert "target:" in text and "resource_remove" in text and "Bar" in text and "Old" not in text
    leading = tmp_path / "leading.yaml"
    leading.write_text(
        "hooks:\n"
        "  - {class: Old, selector: old}\n"
        "target:\n"
        "  bundle_id: com.x\n"
        '  version: { exact: "1" }\n'
        "patches:\n"
        "  - {type: resource_remove, id: r, path: x}\n"
    )
    result = runner.invoke(cli_app, ["hooks", "manifest", "--dir", str(src), "--inplace", str(leading)])
    assert result.exit_code == 0, result.output
    assert leading.read_text().count("hooks:") == 1 and "Bar" in leading.read_text()


def test_cli_hooks_diff_non_required_regression_exits_zero(
    objc_macho_binary: Path, fake_ipa: Path, tmp_path: Path
) -> None:
    import plistlib
    import zipfile

    app_dir = tmp_path / "Payload" / "Test.app"
    app_dir.mkdir(parents=True)
    (app_dir / "Test").write_bytes(objc_macho_binary.read_bytes())
    (app_dir / "Info.plist").write_bytes(
        plistlib.dumps(
            {
                "CFBundleIdentifier": "com.example.test",
                "CFBundleExecutable": "Test",
                "CFBundleShortVersionString": "1.0",
                "CFBundleVersion": "1",
            }
        )
    )
    old_ipa = tmp_path / "old.ipa"
    with zipfile.ZipFile(old_ipa, "w") as z:
        for p in app_dir.rglob("*"):
            if p.is_file():
                z.write(p, p.relative_to(tmp_path))
    hooks = tmp_path / "hooks.yaml"
    hooks.write_text(
        "target:\n"
        "  bundle_id: com.example.test\n"
        '  version: { exact: "1.0" }\n'
        "patches:\n"
        "  - {type: resource_remove, id: r, path: x}\n"
        "hooks:\n"
        '  - {class: Foo, selector: "doIt:", required: false}\n'
    )
    result = runner.invoke(
        cli_app, ["hooks", "diff", "--old", str(old_ipa), "--new", str(fake_ipa), "--patches", str(hooks)]
    )
    assert result.exit_code == 0, result.output
    assert "regressed" in result.stdout and "non-required" in result.output
