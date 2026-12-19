# SPDX-License-Identifier: GPL-3.0-or-later
"""Hook verification: status classification against a synthetic MachOAnalysis."""

import pytest

from ipa_forge.hooks.verify import HookDecl, failing, verify_hooks
from ipa_forge.machO.objc import MachOAnalysis, MachOClass


def _analysis() -> MachOAnalysis:
    return MachOAnalysis(
        classes={
            "DemoThing": MachOClass(name="DemoThing", super_name=None, inst={"doIt:": "v@:"}, cls={"makeIt": "@@:"}),
            "DemoChild": MachOClass(name="DemoChild", super_name="DemoThing"),
            "DemoCustom": MachOClass(name="DemoCustom", super_name="«external»"),
            "DemoView": MachOClass(name="DemoView", super_name="«external»", inst={"setHidden:": "v@:B"}),
            "DemoWindow": MachOClass(
                name="DemoWindow", super_name="«external»", inst={"motionEnded:withEvent:": "v@:q@"}
            ),
        },
        classnames={"DemoThing", "DemoChild", "DemoGone", "DemoWalkMissed", "DemoResponse"},
        selectors={
            "doIt:",
            "makeIt",
            "setHidden:",
            "motionEnded:withEvent:",
            "extraDataArray",
            "orphan:",
            "externalOnly:",
            "declaredButUnparsed:",
        },
        # methnames = selectors DECLARED as methods somewhere (protocols etc.);
        # a selector referenced but absent here is dead (no IMP to swizzle).
        methnames={"doIt:", "makeIt", "setHidden:", "motionEnded:withEvent:", "extraDataArray", "declaredButUnparsed:"},
        main_executable=None,
        # raw bytes: the name/selector cstrings the verifier cross-checks
        raw_data=[b"\x00DemoBytePresent\x00\x00DemoByteSelector:\x00\x00other\x00"],
    )


def _statuses(analysis, hooks) -> dict[tuple[str, str], str]:
    return {(r.class_name, r.selector): r.status for r in verify_hooks(analysis, hooks)}


def test_direct_hook_ok():
    a = _analysis()
    r = verify_hooks(a, [HookDecl("DemoThing", "doIt:")])
    assert r[0].status == "ok" and r[0].ok


def test_inherited_hook_ok():
    a = _analysis()
    r = verify_hooks(a, [HookDecl("DemoChild", "doIt:")])
    assert r[0].status == "ok-inherited" and r[0].ok


def test_class_method_kind():
    a = _analysis()
    r = verify_hooks(a, [HookDecl("DemoThing", "makeIt", kind="class")])
    assert r[0].status == "ok"
    r2 = verify_hooks(a, [HookDecl("DemoThing", "makeIt", kind="instance")])
    assert r2[0].status != "ok"  # instance pool has no makeIt


def test_absent_class_fails():
    a = _analysis()
    r = verify_hooks(a, [HookDecl("DemoMissing", "x")])
    assert r[0].status == "missing-class" and not r[0].ok


def test_absent_class_with_raw_string_is_unverified():
    # the class name exists as a cstring in the binary but the class-table
    # walk missed it: a parser gap, so soft-fail instead of missing-class
    a = _analysis()
    r = verify_hooks(a, [HookDecl("DemoBytePresent", "doIt:")])
    assert r[0].status == "unverified" and not r[0].ok
    assert "string present" in r[0].detail


def test_absent_class_without_raw_string_is_missing():
    a = _analysis()
    r = verify_hooks(a, [HookDecl("DemoAbsentEverywhere", "doIt:")])
    assert r[0].status == "missing-class"


def test_missing_selector_with_raw_string_is_unverified():
    # the selector string exists in the binary but in no parsed method list
    a = _analysis()
    r = verify_hooks(a, [HookDecl("DemoThing", "DemoByteSelector:")])
    assert r[0].status == "unverified" and not r[0].ok
    assert "string present" in r[0].detail


def test_swift_class_absent_is_unverified_not_ok_system():
    # a Swift-mangled class the walk missed must not be labelled a system
    # class — that would hide drift
    a = _analysis()
    r = verify_hooks(a, [HookDecl("_TtC12SomeModule15SomeView", "doIt:")])
    assert r[0].status == "unverified" and not r[0].ok


def test_system_class_with_referenced_selector_still_ok_system():
    a = _analysis()
    r = verify_hooks(a, [HookDecl("UIView", "setHidden:")])
    assert r[0].status == "ok-system" and r[0].ok


def test_classname_only_is_unverified_not_missing():
    a = _analysis()
    r = verify_hooks(a, [HookDecl("DemoWalkMissed", "any")])
    assert r[0].status == "unverified"


def test_selector_nowhere_fails():
    a = _analysis()
    r = verify_hooks(a, [HookDecl("DemoThing", "nope:")])
    assert r[0].status == "missing-selector" and not r[0].ok


def test_selector_only_on_other_class_is_elsewhere():
    a = _analysis()
    # "setHidden:" exists on DemoView, not DemoThing -> real no-op risk
    r = verify_hooks(a, [HookDecl("DemoThing", "setHidden:")])
    assert r[0].status == "elsewhere" and not r[0].ok


def test_system_superclass_method_is_ok_inherited():
    a = _analysis()
    # DemoCustom's super is external; setHidden: is a UIKit method -> attaches
    r = verify_hooks(a, [HookDecl("DemoCustom", "setHidden:")])
    assert r[0].status == "ok-inherited" and r[0].ok


def test_uiresponder_event_method_on_external_ancestry_is_ok_inherited():
    # Found empirically on a real app binary: a root view controller hooks
    # motionEnded:withEvent: (a shake gesture) for a settings shortcut. The
    # selector is only implemented on unrelated window classes (here:
    # DemoWindow), so before motionEnded:withEvent: was added to
    # _SYSTEM_SELECTORS this misclassified as "elsewhere" (real no-op risk)
    # even though every UIViewController inherits a default UIResponder
    # implementation and the hook attaches fine at runtime.
    a = _analysis()
    r = verify_hooks(a, [HookDecl("DemoCustom", "motionEnded:withEvent:")])
    assert r[0].status == "ok-inherited" and r[0].ok


def test_system_class_referenced_selector():
    a = _analysis()
    r = verify_hooks(a, [HookDecl("NSView", "setHidden:")])
    assert r[0].status == "ok-system" and r[0].ok


def test_system_class_unreferenced_selector_unverified():
    a = _analysis()
    r = verify_hooks(a, [HookDecl("NSView", "secretPrivate:")])
    assert r[0].status == "unverified" and not r[0].ok


def test_added_hook_referenced_is_ok():
    a = _analysis()
    # app calls playerAdsArray (selrefs) but no class implements it -> the add fills a hole
    r = verify_hooks(a, [HookDecl("DemoResponse", "extraDataArray", added=True)])
    assert r[0].status == "ok" and r[0].ok


def test_added_hook_absent_is_ok():
    a = _analysis()
    r = verify_hooks(a, [HookDecl("DemoResponse", "brandNewThing", added=True)])
    assert r[0].status == "added" and r[0].ok


def test_required_failure_is_failing():
    a = _analysis()
    hooks = [
        HookDecl("DemoThing", "doIt:", required=True),
        HookDecl("DemoMissing", "x", required=True),
    ]
    results = verify_hooks(a, hooks)
    assert [r.class_name for r in failing(results)] == ["DemoMissing"]


def test_pipeline_hook_report_shape():
    """The pipeline serializes HookResult to dicts; verify the shape here."""
    from ipa_forge.hooks.verify import HookResult

    r = HookResult("DemoThing", "doIt:", "instance", "ok", "on DemoThing", required=False)
    d = {
        "class": r.class_name,
        "selector": r.selector,
        "kind": r.kind,
        "status": r.status,
        "detail": r.detail,
        "required": r.required,
    }
    assert d["status"] == "ok" and d["required"] is False


def test_hook_spec_yaml_roundtrip():
    """A patch definition with a `hooks:` section parses (schema integration)."""
    import tempfile
    from pathlib import Path

    from ipa_forge.patch.loader import load_patch_definition

    yaml_text = """
target:
  bundle_id: "com.example.synthetic"
  version: { exact: "1.0.0" }
patches:
  - id: "rename"
    type: plist_edit
    action: "set"
    key: "CFBundleDisplayName"
    value: "Patched"
hooks:
  - class: "DemoThing"
    selector: "doIt:"
    required: true
  - class: "DemoConfig"
    selector: "enableExtraFeature"
    kind: class
    added: true
"""
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "def.yaml"
        p.write_text(yaml_text)
        d = load_patch_definition(p)
    assert d.hooks is not None and len(d.hooks) == 2
    assert d.hooks[0].class_name == "DemoThing"
    assert d.hooks[0].selector == "doIt:"
    assert d.hooks[0].required is True
    assert d.hooks[1].kind == "class" and d.hooks[1].added is True


def test_hook_spec_rejects_bad_kind():
    import tempfile
    from pathlib import Path

    from ipa_forge.patch.loader import PatchLoadError, load_patch_definition

    yaml_text = """
target:
  bundle_id: "com.example.synthetic"
  version: { exact: "1.0.0" }
patches:
  - id: "rename"
    type: plist_edit
    action: "set"
    key: "CFBundleDisplayName"
    value: "Patched"
hooks:
  - class: "DemoThing"
    selector: "doIt:"
    kind: "bogus"
"""
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "bad.yaml"
        p.write_text(yaml_text)
        with pytest.raises(PatchLoadError):
            load_patch_definition(p)


def test_referenced_only_selector_is_dead():
    """A selector in selrefs but NOT declared as any method name cannot be
    swizzled (no IMP exists) — the hook cannot attach. This is the class of
    bug a referenced-but-undeclared selector represents in practice."""
    a = _analysis()  # "orphan:" is referenced but absent from methnames
    r = verify_hooks(a, [HookDecl("DemoThing", "orphan:")])
    assert r[0].status == "referenced-only"
    assert not r[0].ok


def test_methname_declared_selector_stays_unverified():
    """Declared as a method somewhere (protocol/category/undecoded list) but
    not in any parsed class method list — a parser gap, kept soft."""
    a = _analysis()  # "declaredButUnparsed:" is in methnames but no class has it
    r = verify_hooks(a, [HookDecl("DemoThing", "declaredButUnparsed:")])
    assert r[0].status == "unverified"


# --- unverified is a parser gap, not drift (A4) -----------------------------
# `HookResult.ok` is False for `unverified`, and the pipeline used to fail any
# not-ok *required* hook. That made a parser gap on a load-bearing hook refuse
# to patch a perfectly good binary -- while every doc described the status as a
# soft warning. Only BLOCKING_STATUSES may fail a run.


def test_status_groups_are_exhaustive_and_disjoint():
    from ipa_forge.hooks.verify import BLOCKING_STATUSES, OK_STATUSES, HookStatus

    all_statuses = set(HookStatus.__args__)
    assert not (OK_STATUSES & BLOCKING_STATUSES)
    # exactly one status is neither: the parser-gap signal
    assert all_statuses - OK_STATUSES - BLOCKING_STATUSES == {"unverified"}


def test_unverified_is_unknown_not_blocking():
    from ipa_forge.hooks.verify import HookResult

    r = HookResult("C", "s", "instance", "unverified", required=True)
    assert not r.ok and not r.blocking and r.unknown


@pytest.mark.parametrize("status", sorted(["missing-class", "missing-selector", "elsewhere", "referenced-only"]))
def test_real_drift_statuses_block(status):
    from ipa_forge.hooks.verify import HookResult

    r = HookResult("C", "s", "instance", status)  # type: ignore[arg-type]
    assert r.blocking and not r.ok and not r.unknown


def test_blocking_excludes_unverified_while_failing_includes_it():
    from ipa_forge.hooks.verify import HookResult, blocking

    results = [
        HookResult("Gap", "s", "instance", "unverified", required=True),
        HookResult("Gone", "s", "instance", "missing-class", required=True),
    ]
    assert [r.class_name for r in blocking(results)] == ["Gone"]
    # failing() still surfaces the gap, because a report should show it
    assert [r.class_name for r in failing(results)] == ["Gap", "Gone"]


LIFECYCLE = [
    "viewWillAppear:",
    "viewWillDisappear:",
    "viewWillLayoutSubviews",
    "viewDidLayoutSubviews",
    "loadView",
    "willMoveToSuperview:",
    "willMoveToWindow:",
]


@pytest.mark.parametrize("sel", LIFECYCLE)
def test_uikit_lifecycle_method_on_external_ancestry_is_ok_inherited(sel):
    # Found on Spotify 9.1.88: Swift view controllers (external
    # UIViewController ancestry) hooked for -viewWillAppear:, while the
    # selector is only implemented on unrelated app classes, were
    # misclassified "elsewhere" although UIKit supplies the method.
    a = MachOAnalysis(
        classes={
            "AppVC": MachOClass(name="AppVC", super_name="«external»"),
            "OtherVC": MachOClass(name="OtherVC", super_name="«external»", inst={sel: "v@:B"}),
        },
        classnames={"AppVC", "OtherVC"},
        selectors={sel},
        main_executable="AppVC",
    )
    r = verify_hooks(a, [HookDecl("AppVC", sel)])
    assert r[0].status == "ok-inherited" and r[0].ok
