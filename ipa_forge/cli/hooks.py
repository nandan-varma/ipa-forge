# SPDX-License-Identifier: GPL-3.0-or-later
"""`forge hooks` subcommands: verify / audit / find / manifest / diff.

Hook verification catches the silent no-ops that version drift causes: a
class/selector rename in a newer app build and the dylib hook just stops
firing. These commands turn that into a checkable report against the actual
binary (main executable + every embedded framework).

Every command accepts ``--app-dir`` in place of the IPA: point it at an
already-extracted ``Payload/<App>.app`` directory to skip the (potentially
slow) re-extraction when iterating on the same app — e.g. after one
``forge patch`` run the working bundle can be reused for the whole
verify/fix/verify loop.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path
from typing import NoReturn

import typer

from ipa_forge.analysis.type_encoding import decode_method_signature
from ipa_forge.bundle.ipa import load_bundle
from ipa_forge.cli.common import extract_or_use as _extract_or_use
from ipa_forge.cli.common import resolve_app_path
from ipa_forge.hooks.scan import scan_hook_sources
from ipa_forge.hooks.verify import HookDecl, verify_hooks
from ipa_forge.machO.objc import analyze_bundle
from ipa_forge.patch.loader import PatchLoadError, load_patch_definition


def _clean_error(e: Exception) -> NoReturn:
    message = " ".join(str(e).splitlines())
    typer.secho(f"error: {message}", fg=typer.colors.RED, err=True)
    raise typer.Exit(code=1) from None


app = typer.Typer(help="Mach-O Objective-C hook verification (catches silent no-ops on version drift).")


@app.command("verify")
def hooks_verify(
    ipa: Path | None = typer.Option(None, "--ipa", exists=True, help="Input .ipa (not needed when --app-dir is given)"),
    patches: Path = typer.Option(..., "--patches", exists=True, help="Patch definition with a `hooks:` section"),
    app_dir: Path | None = typer.Option(
        None,
        "--app-dir",
        exists=True,
        help="Already-extracted Payload/<App>.app directory to analyze instead of re-extracting the IPA",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit structured JSON"),
    required_only: bool = typer.Option(False, "--required-only", help="Only print hooks that fail to attach"),
    show_types: bool = typer.Option(
        False,
        "--types",
        help="Print each hook's real method signature (from its type encoding) -- write the hook "
        "block with exactly these argument/return types",
    ),
) -> None:
    """Verify every declared hook in the patch definition against the app binary.
    Exit code 0 = all required hooks attach; 1 = a required hook is missing."""
    with tempfile.TemporaryDirectory(prefix="ipa_forge_hooks_") as tmp:
        app_path = _extract_or_use(ipa, app_dir, Path(tmp))
        try:
            bundle = load_bundle(app_path)
            definition = load_patch_definition(patches)
        except (ValueError, OSError, KeyError, PatchLoadError) as e:
            _clean_error(e)
        decls = [HookDecl(h.class_name, h.selector, h.kind, h.added, h.required) for h in (definition.hooks or [])]
        if not decls:
            typer.echo(
                json.dumps({"hooks": []})
                if json_output
                else "No hooks declared in this definition (add a `hooks:` section)."
            )
            raise typer.Exit(code=0)
        try:
            analysis = analyze_bundle(bundle)
        except (ValueError, OSError, subprocess.CalledProcessError) as e:
            _clean_error(e)
        results = verify_hooks(analysis, decls)
        if json_output:
            typer.echo(json.dumps({"hooks": [asdict(r) for r in results if not required_only or not r.ok]}, indent=2))
            raise typer.Exit(code=1 if any(r.blocking and r.required for r in results) else 0)
        for r in results:
            if required_only and r.ok:
                continue
            color = typer.colors.GREEN if r.ok else (typer.colors.RED if r.blocking else typer.colors.YELLOW)
            flag = "" if r.ok else f"  ({r.detail})"
            label = f"[{r.status:16}] {r.class_name} "
            label += f"{'+' if r.kind == 'class' else '-'}[{r.selector}]{flag}"
            typer.secho(label, fg=color)
            if show_types:
                sign = "+" if r.kind == "class" else "-"
                sig = f"{sign} {decode_method_signature(r.selector, r.encoding)}" if r.encoding else "(not decoded)"
                typer.echo(f"{'':19}{sig}   {r.encoding}")
        bad = [r for r in results if r.blocking and r.required]
        attach = sum(1 for r in results if r.ok)
        unknown = sum(1 for r in results if r.unknown)
        summary = f"{attach}/{len(results)} hooks attach"
        if unknown:
            summary += f"; {unknown} unverified (parser gap -- check on device)"
        summary += f"; {len(bad)} required hook(s) failing."
        typer.echo(summary)
        raise typer.Exit(code=1 if bad else 0)


@app.command("audit")
def hooks_audit(
    ipa: Path | None = typer.Option(None, "--ipa", exists=True, help="Input .ipa (not needed when --app-dir is given)"),
    dylib_src: Path = typer.Option(..., "--dir", exists=True, help="Directory of tweak sources (*.m/*.h) to scan"),
    app_dir: Path | None = typer.Option(
        None,
        "--app-dir",
        exists=True,
        help="Already-extracted Payload/<App>.app directory to analyze instead of re-extracting the IPA",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit structured JSON"),
    patches: Path | None = typer.Option(
        None,
        "--patches",
        exists=True,
        help="Patch definition with a `hooks:` section -- cross-check it against what the source scan finds "
        "and flag hooks the source calls that aren't declared (so --dry-run isn't gating on them)",
    ),
) -> None:
    """Scan ObjC tweak sources for hook calls and verify each target against
    the app binary. Catches hooks the author wrote but a newer app version
    broke. With --patches, also catches hooks the author wrote but forgot to
    declare in the `hooks:` block -- those never get checked by --dry-run."""
    definition = None
    if patches is not None:
        try:
            definition = load_patch_definition(patches)
        except (PatchLoadError, OSError, ValueError) as e:
            _clean_error(e)
    decls = scan_hook_sources(dylib_src)
    if definition is not None:
        declared_by_key = {(h.class_name, h.selector, h.kind): h for h in (definition.hooks or [])}
        decls = [
            replace(
                d,
                required=declared_by_key[(d.class_name, d.selector, d.kind)].required,
                added=d.added or declared_by_key[(d.class_name, d.selector, d.kind)].added,
            )
            if (d.class_name, d.selector, d.kind) in declared_by_key
            else d
            for d in decls
        ]
    if not decls:
        typer.echo(
            json.dumps({"hooks": [], "undeclared": []}) if json_output else "No hook calls found in the sources."
        )
        raise typer.Exit(code=0)
    with tempfile.TemporaryDirectory(prefix="ipa_forge_hooks_") as tmp:
        app_path = _extract_or_use(ipa, app_dir, Path(tmp))
        try:
            bundle = load_bundle(app_path)
            analysis = analyze_bundle(bundle)
        except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as e:
            _clean_error(e)
    results = verify_hooks(analysis, decls)
    declared = None
    if definition is not None:
        declared = {(h.class_name, h.selector, h.kind) for h in (definition.hooks or [])}
    undeclared = (
        [d for d in decls if (d.class_name, d.selector, d.kind) not in declared] if declared is not None else []
    )
    bad_required = [r for r in results if r.blocking and r.required]
    mistyped = [r for r in results if r.type_issues]
    if json_output:
        typer.echo(
            json.dumps({"hooks": [asdict(r) for r in results], "undeclared": [asdict(d) for d in undeclared]}, indent=2)
        )
        raise typer.Exit(code=1 if undeclared or mistyped or bad_required else 0)
    statuses = Counter(r.status for r in results)
    typer.echo(f"{len(results)} hooks found in sources: " + ", ".join(f"{k}={v}" for k, v in sorted(statuses.items())))
    for r in results:
        if not r.ok:
            typer.secho(
                f"[{r.status:16}] {r.class_name} {'+' if r.kind == 'class' else '-'}[{r.selector}]  {r.detail}",
                fg=typer.colors.RED if r.blocking and r.required else typer.colors.YELLOW,
            )

    # Block signatures that disagree with the method's ABI compile fine and
    # corrupt memory at runtime -- always fatal.
    if mistyped:
        typer.echo("")
        typer.secho(
            f"{len(mistyped)} hook block(s) declare types that don't match the method (memory corruption):",
            fg=typer.colors.RED,
        )
        for r in mistyped:
            sign = "+" if r.kind == "class" else "-"
            typer.secho(f"  {r.class_name} {sign}[{r.selector}]  real: {sign} "
                        f"{decode_method_signature(r.selector, r.encoding)}", fg=typer.colors.RED)  # fmt: skip
            for issue in r.type_issues:
                typer.secho(f"    - {issue}", fg=typer.colors.RED)

    if bad_required:
        typer.secho(f"{len(bad_required)} required hook(s) failed to attach", fg=typer.colors.RED)

    if definition is None:
        if mistyped or bad_required:
            raise typer.Exit(code=1)
        return
    assert patches is not None
    if undeclared:
        typer.echo("")
        typer.secho(
            f"{len(undeclared)} hook(s) found in sources but missing from {patches.name}'s `hooks:` block "
            f"(--dry-run does not gate on these):",
            fg=typer.colors.RED,
        )
        for d in undeclared:
            typer.secho(f"  {d.class_name} {'+' if d.kind == 'class' else '-'}[{d.selector}]", fg=typer.colors.RED)
        raise typer.Exit(code=1)
    typer.echo(f"\nAll {len(decls)} source hooks are declared in {patches.name}'s `hooks:` block.")
    if mistyped or bad_required:
        raise typer.Exit(code=1)


@app.command("find")
def hooks_find(
    selectors: list[str] = typer.Argument(..., help="Selectors to look up, e.g. 'someMethod:'"),
    json_output: bool = typer.Option(False, "--json", help="Emit structured JSON"),
    ipa: Path | None = typer.Option(None, "--ipa", exists=True, help="Input .ipa (not needed when --app-dir is given)"),
    app_dir: Path | None = typer.Option(
        None,
        "--app-dir",
        exists=True,
        help="Already-extracted Payload/<App>.app directory to analyze instead of re-extracting the IPA",
    ),
) -> None:
    """Reverse lookup: which classes implement a selector? Distinguishes a real
    method (swizzle-able) from a bare reference (referenced-only — no IMP
    exists, the hook cannot attach). This is the first check when a hook
    'attaches per verify' but does nothing on device."""
    with tempfile.TemporaryDirectory(prefix="ipa_forge_hooks_") as tmp:
        app_path = _extract_or_use(ipa, app_dir, Path(tmp))
        try:
            bundle = load_bundle(app_path)
            analysis = analyze_bundle(bundle)
        except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as e:
            _clean_error(e)

    lookups = []
    for selector in selectors:
        if len(selectors) > 1 and not json_output:
            typer.echo(f"{selector}:")
        inst: list[str] = []
        cls: list[str] = []
        for name, c in analysis.classes.items():
            if selector in c.inst:
                inst.append(name)
            if selector in c.cls:
                cls.append(name)
        for category in analysis.categories:
            label = category.class_name or f"category {category.name}"
            if selector in category.inst:
                inst.append(label)
            if selector in category.cls:
                cls.append(label)

        similar = sorted(s for s in analysis.selectors if selector in s and s != selector)[:10]
        if json_output:
            status = (
                "implemented"
                if inst or cls
                else "declared"
                if selector in analysis.methnames
                else "referenced-only"
                if selector in analysis.selectors
                else "not-found"
            )
            lookups.append(
                {
                    "selector": selector,
                    "instance_classes": sorted(inst),
                    "class_classes": sorted(cls),
                    "status": status,
                    "similar": similar,
                }
            )
            continue

        if inst:
            typer.echo(f"instance method on {len(inst)} class(es):")
            for n in sorted(inst):
                typer.echo(f"  -[{n} {selector}]")
        if cls:
            typer.echo(f"class method on {len(cls)} class(es):")
            for n in sorted(cls):
                typer.echo(f"  +[{n} {selector}]")

        if not inst and not cls:
            if selector in analysis.methnames:
                typer.secho(
                    f"declared as a method name somewhere (protocol/category) but no parsed class implements "
                    f"{selector} — the hook may attach if a class you did not scan provides it",
                    fg=typer.colors.YELLOW,
                )
            elif selector in analysis.selectors:
                typer.secho(
                    f"REFERENCED-ONLY: the binary references {selector} but no class declares it — "
                    f"there is no IMP to swizzle, so a hook on it cannot attach",
                    fg=typer.colors.RED,
                )
            else:
                typer.secho(f"{selector} not found anywhere in the binary", fg=typer.colors.RED)

        # similar selectors, to catch renames
        similar = sorted(s for s in analysis.selectors if selector in s and s != selector)[:10]
        if similar:
            typer.echo("\nselectors containing the lookup text:")
            for s in similar:
                typer.echo(f"  {s}")

    if json_output:
        typer.echo(json.dumps(lookups, indent=2))


def _replace_hooks_block(text: str, block: str) -> str:
    """Replace the top-level `hooks:` block while preserving surrounding YAML."""
    lines = text.splitlines(keepends=True)
    start: int | None = None
    for i, line in enumerate(lines):
        if line.startswith("hooks:") or line.startswith("hooks :"):
            start = i
            break
    if start is None:
        if not text:
            return block
        return text + ("" if text.endswith("\n\n") else "\n" if text.endswith("\n") else "\n\n") + block
    end = start + 1
    while end < len(lines):
        line = lines[end]
        if line.strip() == "" or line[:1] in (" ", "\t"):
            end += 1
            continue
        break
    return "".join(lines[:start]) + block + "".join(lines[end:])


def _write_definition_atomic(path: Path, text: str) -> None:
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
        ) as f:
            f.write(text)
            tmp_path = Path(f.name)
        load_patch_definition(tmp_path)
        tmp_path.replace(path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


@app.command("manifest")
def hooks_manifest(
    dylib_src: Path = typer.Option(..., "--dir", exists=True, help="Directory of tweak sources (*.m)"),
    required: Path | None = typer.Option(
        None, "--required", exists=True, help="Optional file with 'ClassName selector' lines to mark required: true"
    ),
    inplace: Path | None = typer.Option(
        None,
        "--inplace",
        exists=False,
        help="Patch definition YAML to update in place: replace its `hooks:` block with the generated one",
    ),
) -> None:
    """Emit a `hooks:` YAML block from the hook calls in tweak sources — the
    block goes into the patch definition's `hooks:` section so dry-run
    verifies every hook against the real binary. With --inplace the block is
    written straight into the patch definition (replacing the old hooks).
    Covers any `<prefix>HookInstance/HookClass/ConfigBool/AddInstanceMethod` naming convention."""
    decls = scan_hook_sources(dylib_src)
    if not decls:
        typer.echo("No hook calls found in the sources.")
        raise typer.Exit(code=0)

    required_set: set[tuple[str, str]] = set()
    if required:
        try:
            required_text = required.read_text()
        except OSError as e:
            _clean_error(e)
        for line in required_text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(None, 1)
            if len(parts) == 2:
                required_set.add((parts[0], parts[1]))

    lines = ["hooks:"]
    for d in decls:
        lines.append(f'  - class: "{d.class_name}"')
        lines.append(f'    selector: "{d.selector}"')
        lines.append(f"    kind: {d.kind}")
        if d.added:
            lines.append("    added: true")
        if (d.class_name, d.selector) in required_set:
            lines.append("    required: true")
    block = "\n".join(lines) + "\n"

    if inplace:
        try:
            text = inplace.read_text(encoding="utf-8")
            new_text = _replace_hooks_block(text, block)
            _write_definition_atomic(inplace, new_text)
        except (OSError, UnicodeError, PatchLoadError, ValueError) as e:
            _clean_error(e)
        typer.echo(f"wrote {len(decls)} hooks into {inplace}")
        raise typer.Exit(code=0)

    typer.echo(block.rstrip("\n"))
    typer.secho(f"# {len(decls)} hooks ({len(required_set)} required)", fg=typer.colors.BRIGHT_BLACK)


@app.command("diff")
def hooks_diff(
    old_ipa: Path | None = typer.Option(
        None, "--old", exists=True, help="Previously-working .ipa (not needed with --old-app-dir)"
    ),
    new_ipa: Path | None = typer.Option(None, "--new", exists=True, help="New .ipa (not needed with --new-app-dir)"),
    patches: Path = typer.Option(..., "--patches", exists=True, help="Patch definition with a `hooks:` section"),
    old_app_dir: Path | None = typer.Option(
        None, "--old-app-dir", exists=True, help="Extracted Payload/<App>.app of the old build"
    ),
    new_app_dir: Path | None = typer.Option(
        None, "--new-app-dir", exists=True, help="Extracted Payload/<App>.app of the new build"
    ),
) -> None:
    """Compare hook attachment between two IPAs — the porting aid. Shows every
    hook whose status changed, highlighting ones that regressed (would no-op
    on the new version). Exit 1 if a required hook regressed."""
    with tempfile.TemporaryDirectory(prefix="ipa_forge_hooks_") as tmp:
        try:
            old_path = resolve_app_path(old_ipa, old_app_dir, Path(tmp) / "old")
            new_path = resolve_app_path(new_ipa, new_app_dir, Path(tmp) / "new")
        except (ValueError, OSError, subprocess.CalledProcessError) as e:
            _clean_error(e)
        try:
            bundle_old = load_bundle(old_path)
            bundle_new = load_bundle(new_path)
            definition = load_patch_definition(patches)
            decls = [HookDecl(h.class_name, h.selector, h.kind, h.added, h.required) for h in (definition.hooks or [])]
            if not decls:
                typer.echo("No hooks declared in the definition (add a `hooks:` section).")
                raise typer.Exit(code=0)
            old_results = {
                (r.class_name, r.selector, r.kind): r for r in verify_hooks(analyze_bundle(bundle_old), decls)
            }
            new_results = {
                (r.class_name, r.selector, r.kind): r for r in verify_hooks(analyze_bundle(bundle_new), decls)
            }
        except (ValueError, OSError, KeyError, PatchLoadError, subprocess.CalledProcessError) as e:
            _clean_error(e)

    regressed = 0
    required_regressed = 0
    for d in decls:
        key = (d.class_name, d.selector, d.kind)
        old = old_results.get(key)
        new = new_results.get(key)
        if old is None or new is None:
            continue
        if old.ok and not new.ok:
            regressed += 1
            if d.required:
                required_regressed += 1
            typer.secho(
                f"[{old.status:14} -> {new.status:14}] {d.class_name} "
                f"{'+' if d.kind == 'class' else '-'}[{d.selector}]  REGRESSED",
                fg=typer.colors.RED,
            )
        elif old.status != new.status:
            typer.secho(
                f"[{old.status:14} -> {new.status:14}] {d.class_name} "
                f"{'+' if d.kind == 'class' else '-'}[{d.selector}]",
                fg=typer.colors.YELLOW,
            )
    if required_regressed:
        suffix = " — required hook broken"
    elif regressed:
        suffix = " (non-required only; exit 0)"
    else:
        suffix = "."
    typer.echo(f"{regressed} hook(s) regressed{suffix}")
    raise typer.Exit(code=1 if required_regressed else 0)
