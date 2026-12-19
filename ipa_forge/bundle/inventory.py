# SPDX-License-Identifier: GPL-3.0-or-later
"""Bottom-up nested-executable inventory walker.

Classification is purely structural (by containing directory suffix), never
by bundle/app identifier -- this keeps the core engine app-agnostic per the
architecture's core rule.
"""

from __future__ import annotations

from pathlib import Path

from ipa_forge.bundle.models import AppBundle, MachOKind, MachOTarget
from ipa_forge.bundle.plist import read_plist
from ipa_forge.machO.detect import is_macho_file
from ipa_forge.paths import archive_path_for_app_relative

_OWNING_BUNDLE_SUFFIX: dict[MachOKind, str] = {"appex": ".appex", "watch_app": ".app"}
_BUNDLE_SUFFIXES = (".appex", ".app", ".framework")


def _read_bundle_executable(bundle_dir: Path, cache: dict[Path, str | None]) -> str | None:
    if bundle_dir in cache:
        return cache[bundle_dir]
    executable: str | None = None
    try:
        plist = read_plist(bundle_dir / "Info.plist")
    except (OSError, ValueError):
        plist = None
    if isinstance(plist, dict):
        value = plist.get("CFBundleExecutable")
        if isinstance(value, str) and value:
            executable = value
    if executable is None:
        for suffix in _BUNDLE_SUFFIXES:
            if bundle_dir.name.endswith(suffix):
                executable = bundle_dir.name[: -len(suffix)]
                break
    cache[bundle_dir] = executable
    return executable


def _classify(rel: Path, main_executable_name: str, app_root: Path, cache: dict[Path, str | None]) -> MachOKind:
    parts = rel.parts
    if len(parts) == 1 and parts[0] == main_executable_name:
        return "main"

    # Inspect the innermost containing bundle directory. A Mach-O is only an
    # .appex/.app ("watch_app")/framework executable when it is that bundle's
    # main executable; dylibs and helpers nested inside bundles keep their own
    # kind instead of being mistaken for the enclosing bundle.
    for i in range(len(parts) - 2, -1, -1):
        name = parts[i]
        if not name.endswith(_BUNDLE_SUFFIXES):
            continue
        bundle_rel = Path(*parts[: i + 1])
        bundle_dir = app_root.joinpath(*parts[: i + 1])
        expected = _read_bundle_executable(bundle_dir, cache)
        direct_main = rel.parent == bundle_rel and expected is not None and rel.name == expected

        if name.endswith(".appex"):
            if direct_main:
                return "appex"
            return "dylib" if rel.suffix == ".dylib" else "other"
        if name.endswith(".app"):
            if direct_main:
                return "watch_app"
            return "dylib" if rel.suffix == ".dylib" else "other"
        # .framework
        if expected is not None and rel.name == expected:
            return "framework"
        return "dylib" if rel.suffix == ".dylib" else "other"

    if rel.suffix == ".dylib":
        return "dylib"
    return "other"


def _owning_bundle_dir(app_root: Path, rel: Path, kind: MachOKind) -> Path | None:
    """Directory of the bundle (.appex/.app) that owns this target's own
    Info.plist, for kinds that can carry their own provisioning profile."""
    suffix = _OWNING_BUNDLE_SUFFIX.get(kind)
    if suffix is None:
        return None
    parts = rel.parts
    for i in range(len(parts) - 1, -1, -1):
        if parts[i].endswith(suffix):
            return app_root.joinpath(*parts[: i + 1])
    return None


def _read_bundle_id(bundle_dir: Path) -> str | None:
    try:
        plist = read_plist(bundle_dir / "Info.plist")
    except (OSError, ValueError):
        return None
    if not isinstance(plist, dict):
        return None
    bundle_id = plist.get("CFBundleIdentifier")
    return bundle_id if isinstance(bundle_id, str) else None


def build_inventory(bundle: AppBundle) -> list[MachOTarget]:
    """Walk bundle.root for Mach-O executables, returned in bottom-up sign order
    (deepest-nested first; the top-level main executable always last)."""
    app_root = bundle.root
    main_name = bundle.main_executable_name

    targets: list[MachOTarget] = []
    executable_cache: dict[Path, str | None] = {}
    for path in app_root.rglob("*"):
        if not is_macho_file(path):
            continue
        rel = path.relative_to(app_root)
        kind = _classify(rel, main_name, app_root, executable_cache)

        target_bundle_id: str | None
        if kind == "main":
            target_bundle_id = bundle.bundle_id
        else:
            owning_dir = _owning_bundle_dir(app_root, rel, kind)
            target_bundle_id = _read_bundle_id(owning_dir) if owning_dir else None

        targets.append(
            MachOTarget(
                path=path,
                bundle_relative=archive_path_for_app_relative(app_root.name, rel.as_posix()),
                kind=kind,
                depth=len(rel.parts),
                bundle_id=target_bundle_id,
            )
        )

    targets.sort(key=lambda t: (t.kind == "main", -t.depth))
    return targets
