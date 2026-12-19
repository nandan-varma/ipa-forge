# SPDX-License-Identifier: GPL-3.0-or-later
"""Hook verification: classify each declared hook against a MachOAnalysis.

Every status falls into exactly one of three outcomes -- attaches, unknown, or
broken -- and only the third blocks a run.

Attaches (``HookResult.ok``):

- ``ok`` — class parsed and selector found on the class itself.
- ``ok-inherited`` — selector found on an ancestor, or on a system superclass
  such as UIView: it attaches through the inheritance chain.
- ``ok-system`` — class is a system-framework class (not in the app's
  classlist) and the selector is referenced somewhere in the app binary.
- ``added`` — declared ``added: true`` (the tweak adds the method); absence
  is the expected state and counts as a pass.

Unknown (neither ``ok`` nor ``blocking``):

- ``unverified`` — the class or selector demonstrably exists (as a classname
  entry, a cstring, or a declared method name) but the class-table walk could
  not place it. This is a limitation of the parser, not evidence of drift, so
  it never fails a run -- not even for a ``required`` hook. Confirm such a
  hook once on device.

Broken (``HookResult.blocking``) -- the real version-drift signals:

- ``missing-class`` — class absent from the app entirely (renamed/removed).
- ``missing-selector`` — class present but the selector is nowhere in the
  binary: the hook would attach but never fire.
- ``elsewhere`` — selector exists in the binary but not on this class or its
  ancestors: the hook would silently no-op on this class.
- ``referenced-only`` — the selector is referenced but declared as a method
  nowhere, so no IMP exists to swizzle: the dead-hook detector.

A ``required`` hook in the broken group fails the run. Everything else is
reported so that porting to a new version is guided, not blocked.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from ipa_forge.hooks.signature import check_block_signature
from ipa_forge.machO.objc import MachOAnalysis, contains_string

HookStatus = Literal[
    "ok",
    "ok-system",
    "ok-inherited",
    "added",
    "missing-class",
    "missing-selector",
    "elsewhere",
    "referenced-only",
    "unverified",
]

OK_STATUSES = frozenset({"ok", "ok-system", "ok-inherited", "added"})
"""Statuses that mean the hook attaches."""

BLOCKING_STATUSES = frozenset({"missing-class", "missing-selector", "elsewhere", "referenced-only"})
"""Statuses that mean real version drift. Anything in neither set (i.e.
``unverified``) is a parser gap: reported, never fatal. Exported so the CLI
classifies a hook report exactly as the verifier does, instead of repeating
the status names."""

_SYSTEM_PREFIXES = ("NS", "UI", "CA", "AV", "MP", "CF", "CG", "SK", "TUI")

# Selectors hooks commonly target that are defined on system superclasses
# (UIView/UIButton/UIViewController etc.) — not visible in the app's class
# method lists, but inherited at runtime, so the hook attaches fine.
_SYSTEM_SELECTORS = {
    "init",
    "dealloc",
    "layoutSubviews",
    "didMoveToWindow",
    "viewDidAppear:",
    "viewDidLoad",
    "viewDidDisappear:",
    # UIViewController/UIView lifecycle -- same inheritance story. Found on
    # Spotify 9.1.88: Swift view controllers hooked for -viewWillAppear:
    # were misclassified "elsewhere" (the selector only appeared on
    # unrelated app classes).
    "viewWillAppear:",
    "viewWillDisappear:",
    "viewWillLayoutSubviews",
    "viewDidLayoutSubviews",
    "loadView",
    "willMoveToSuperview:",
    "willMoveToWindow:",
    "setHidden:",
    "setFrame:",
    "setBackgroundColor:",
    "setEnabled:",
    "sizeThatFits:",
    "titleLabel",
    "setTitle:forState:",
    "addGestureRecognizer:",
    "setDelegate:",
    "setUserInteractionEnabled:",
    "setAlpha:",
    "setNeedsLayout",
    "removeFromSuperview",
    "setText:",
    "setOn:",
    "setAccessibilityIdentifier:",
    "setValue:forKey:",
    "didMoveToSuperview",
    # UIResponder event-handling methods -- every UIView/UIViewController
    # inherits a default implementation, so hooking one on an app class whose
    # superclass chain ends external (UIViewController/UIView) attaches fine
    # even though no app class overrides it. Found via a real false-positive
    # `elsewhere` classification on a root view controller's -[motionEnded:
    # withEvent:] (a shake-gesture hook): the selector is only implemented on
    # unrelated UIWindow/UIApplication subclasses in that binary, which the
    # ancestry walk (rightly) doesn't associate with a UIViewController.
    "motionEnded:withEvent:",
    "touchesBegan:withEvent:",
    "touchesMoved:withEvent:",
    "touchesEnded:withEvent:",
    "touchesCancelled:withEvent:",
    "pressesBegan:withEvent:",
    "pressesEnded:withEvent:",
    "pressesCancelled:withEvent:",
    "remoteControlReceivedWithEvent:",
}


@dataclass
class HookDecl:
    class_name: str
    selector: str
    kind: Literal["instance", "class"] = "instance"
    added: bool = False
    required: bool = False
    # The hook block's declared C signature, when the source scan saw an
    # inline block literal (``^ret(id self, T1 a, ...)``). ``block_return`` is
    # None when the literal omits it; ``block_params`` includes ``self``.
    block_return: str | None = None
    block_params: list[str] | None = None


@dataclass
class HookResult:
    class_name: str
    selector: str
    kind: Literal["instance", "class"]
    status: HookStatus
    detail: str = ""
    required: bool = False
    # Type encoding of the method the hook binds to (own or inherited), when
    # the walker decoded it. Shown by `forge hooks verify --types`.
    encoding: str = ""
    # ABI mismatches between the hook block's declared signature and
    # ``encoding`` (see hooks/signature.py). Non-empty = memory corruption risk.
    type_issues: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """The hook demonstrably attaches."""
        return self.status in OK_STATUSES

    @property
    def blocking(self) -> bool:
        """Real drift: the hook cannot attach, or would attach and never fire.

        Deliberately excludes ``unverified``, which means the class/selector was
        found in the binary but the walk could not place it. Treating that as a
        failure made a parser gap on a ``required`` hook refuse to patch a
        perfectly good binary -- while every doc described the status as a soft
        warning.
        """
        return self.status in BLOCKING_STATUSES

    @property
    def unknown(self) -> bool:
        """Neither confirmed nor broken -- a parser gap to check on device."""
        return not self.ok and not self.blocking


def _is_system_class(name: str) -> bool:
    return name.startswith(_SYSTEM_PREFIXES) or name in (
        "UITableViewCell",
        "UIColor",
        "UIFont",
        "UIWindow",
        "UIView",
        "UIViewController",
    )


def _methods_for_class(analysis: MachOAnalysis, cls_name: str, kind: Literal["instance", "class"]) -> dict[str, str]:
    """Methods implemented by a class plus any categories attached to it."""
    cls = analysis.classes.get(cls_name)
    pool = "cls" if kind == "class" else "inst"
    methods: dict[str, str] = {}
    if cls is not None:
        methods.update(getattr(cls, pool))
    for category in analysis.categories:
        if category.class_name == cls_name:
            for selector, encoding in getattr(category, pool).items():
                methods.setdefault(selector, encoding)
    return methods


def _ancestry(analysis: MachOAnalysis, name: str) -> list[str]:
    chain: list[str] = []
    seen: set[str] = set()
    cur: str | None = name
    while cur and cur in analysis.classes and cur not in seen:
        seen.add(cur)
        chain.append(cur)
        cur = analysis.classes[cur].super_name
        if cur is None:
            break
    return chain


def verify_hooks(analysis: MachOAnalysis, hooks: list[HookDecl]) -> list[HookResult]:
    results: list[HookResult] = []
    for hook in hooks:
        cls = hook.class_name
        sel = hook.selector
        mc = analysis.classes.get(cls)

        if hook.added:
            # The tweak ADDS the method, but the class still has to exist for
            # the hook to attach. If the binary references the selector
            # (selrefs) but no class implements it, the app is calling into a
            # hole that this add fills — exactly the intended state.
            class_known = (
                cls in analysis.classes
                or cls in analysis.classnames
                or _is_system_class(cls)
                or contains_string(analysis, cls)
            )
            if not class_known:
                results.append(
                    HookResult(
                        cls,
                        sel,
                        hook.kind,
                        "missing-class",
                        "class not found in the binary (added method cannot attach)",
                        hook.required,
                    )
                )
            elif sel in analysis.selectors:
                results.append(
                    HookResult(
                        cls, sel, hook.kind, "ok", "app references this selector; the tweak provides it", hook.required
                    )
                )
            else:
                results.append(
                    HookResult(
                        cls, sel, hook.kind, "added", "method added by the tweak; absence expected", hook.required
                    )
                )
            continue

        if mc is None:
            if cls in analysis.classnames:
                results.append(
                    HookResult(
                        cls,
                        sel,
                        hook.kind,
                        "unverified",
                        "class exists (classname section) but the walk missed it (likely attaches)",
                        hook.required,
                    )
                )
            elif cls.startswith("_Tt"):
                # Swift-mangled class absent from the parsed table. Not a
                # system class — labelling it ok-system would hide drift.
                # Swift classes in __objc_classlist ARE parsed (class_t.data
                # flag bits masked), so this is likely a rename/removal — but
                # some Swift classes (generic ones) are never listed there,
                # so it stays a non-fatal unverified rather than missing.
                results.append(
                    HookResult(
                        cls,
                        sel,
                        hook.kind,
                        "unverified",
                        "Swift class not in the parsed class table "
                        "(likely renamed/removed; generic Swift classes are never listed)",
                        hook.required,
                    )
                )
            elif _is_system_class(cls):
                if sel in analysis.selectors or sel in _SYSTEM_SELECTORS:
                    results.append(
                        HookResult(
                            cls,
                            sel,
                            hook.kind,
                            "ok-system",
                            "system class; selector referenced by the app or a known system API",
                            hook.required,
                        )
                    )
                else:
                    results.append(
                        HookResult(
                            cls,
                            sel,
                            hook.kind,
                            "unverified",
                            "system class; selector not referenced by the app binary",
                            hook.required,
                        )
                    )
            else:
                if contains_string(analysis, cls):
                    # The name exists as a standalone cstring in some image but
                    # the class-table walk missed it — a parser gap, not a
                    # rename. Soft-fail instead of calling it missing.
                    results.append(
                        HookResult(
                            cls,
                            sel,
                            hook.kind,
                            "unverified",
                            "class-name string present in a binary image but the class-table walk missed "
                            "it (likely attaches)",
                            hook.required,
                        )
                    )
                else:
                    results.append(
                        HookResult(cls, sel, hook.kind, "missing-class", "class not found in the binary", hook.required)
                    )
            continue

        # class present — walk the ancestry for the selector
        chain = _ancestry(analysis, cls)
        found = False
        found_at: str | None = None
        for ancestor in chain:
            methods = _methods_for_class(analysis, ancestor, hook.kind)
            if sel in methods:
                found = True
                found_at = ancestor
                break
        if found:
            if found_at == cls:
                results.append(HookResult(cls, sel, hook.kind, "ok", f"on {cls}", hook.required))
            else:
                results.append(
                    HookResult(cls, sel, hook.kind, "ok-inherited", f"inherited from {found_at}", hook.required)
                )
            continue

        # Not in the parsed hierarchy. Two soft cases before we call it broken:
        # (a) a system superclass method (UIView etc.) — attaches via inheritance;
        # (b) the selector exists in the binary but the parser missed the method
        #     list entry (chained-fixup decode gaps) — likely on this class.
        chain_classes = [analysis.classes[c] for c in chain]
        ends_in_system = any(
            (c.super_name == "«external»" or (c.super_name or "").startswith(("NS", "UI"))) for c in chain_classes
        )
        if sel in _SYSTEM_SELECTORS and ends_in_system:
            results.append(
                HookResult(
                    cls,
                    sel,
                    hook.kind,
                    "ok-inherited",
                    "system superclass method (attaches via inheritance)",
                    hook.required,
                )
            )
            continue
        if sel in analysis.selectors:
            parsed_anywhere = any(sel in _methods_for_class(analysis, c, hook.kind) for c in analysis.classes) or any(
                sel in getattr(category, "cls" if hook.kind == "class" else "inst") for category in analysis.categories
            )
            if parsed_anywhere:
                results.append(
                    HookResult(
                        cls,
                        sel,
                        hook.kind,
                        "elsewhere",
                        "selector exists in the binary but not on this class/ancestors (hook would no-op)",
                        hook.required,
                    )
                )
            elif sel in analysis.methnames:
                # Declared as a method name somewhere (a protocol, category or a
                # method list the walker did not decode) — the hook may well
                # attach; keep it soft.
                results.append(
                    HookResult(
                        cls,
                        sel,
                        hook.kind,
                        "unverified",
                        "selector declared as a method somewhere (protocol/category/undecoded list) "
                        "but not in any parsed class method list (likely attaches)",
                        hook.required,
                    )
                )
            else:
                # Referenced (NSSelectorFromString/performSelector/optional
                # protocol sends) but declared as NO method anywhere in the
                # binary — no IMP exists to swizzle, so class_getInstanceMethod
                # returns NULL and the hook cannot attach.
                results.append(
                    HookResult(
                        cls,
                        sel,
                        hook.kind,
                        "referenced-only",
                        "selector referenced by the binary but not declared as a method anywhere "
                        "(no IMP to swizzle; the hook cannot attach unless a system superclass provides it)",
                        hook.required,
                    )
                )
        else:
            if contains_string(analysis, sel):
                results.append(
                    HookResult(
                        cls,
                        sel,
                        hook.kind,
                        "unverified",
                        "selector string present in a binary image but not in any parsed method list "
                        "(parser may have missed it)",
                        hook.required,
                    )
                )
            else:
                results.append(
                    HookResult(
                        cls,
                        sel,
                        hook.kind,
                        "missing-selector",
                        "selector not found anywhere in the binary",
                        hook.required,
                    )
                )
    _attach_encodings(analysis, hooks, results)
    return results


def _attach_encodings(analysis: MachOAnalysis, hooks: list[HookDecl], results: list[HookResult]) -> None:
    """Fill each result's ``encoding`` from the method it binds to (own class
    first, then ancestors) and check any declared block signature against it."""
    for hook, r in zip(hooks, results, strict=True):
        for ancestor in _ancestry(analysis, hook.class_name):
            enc = _methods_for_class(analysis, ancestor, hook.kind).get(hook.selector)
            if enc:
                r.encoding = enc
                break
        if r.encoding and hook.block_params is not None and not hook.added:
            r.type_issues = check_block_signature(r.encoding, hook.block_return, hook.block_params)


def failing(results: list[HookResult]) -> list[HookResult]:
    """Everything that did not confirm -- broken *and* unverified. For display:
    a report should surface a parser gap, even though it does not block."""
    return [r for r in results if not r.ok]


def blocking(results: list[HookResult]) -> list[HookResult]:
    """Only the hooks that genuinely cannot attach. This is the set a run fails
    on (when `required`); see `HookResult.blocking`."""
    return [r for r in results if r.blocking]
