# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare Payload inventories and replay the manifest's recorded binary edits."""

from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from ipa_forge.manifest import sha256_of


def _inventory(archive: ZipFile) -> set[str]:
    names = [i.filename for i in archive.infolist() if not i.is_dir() and i.filename.startswith("Payload/")]
    if len(names) != len(set(names)):
        raise ValueError("duplicate Payload archive entries")
    return set(names)


def _validate_relative(path: str) -> str:
    if not isinstance(path, str):
        raise TypeError("manifest file paths must be strings")
    if not path or "\0" in path or "\\" in path:
        raise ValueError(f"invalid manifest file path: {path!r}")
    if path.startswith("/"):
        raise ValueError(f"invalid manifest file path: {path}")
    pure = PurePosixPath(path)
    if pure.is_absolute() or ".." in pure.parts or str(pure) == ".":
        raise ValueError(f"invalid manifest file path: {path}")
    return str(pure)


def _archive_path(path: str, prefix: str) -> str:
    # Older manifests recorded temporary extraction paths (absolute, containing
    # /Payload/<App>.app/). New ones are relative to the app root. Only treat a
    # leading Payload/ or an absolute legacy path as archive-rooted; a nested
    # .app/ component in an app-relative path (Watch/Watch.app/...) is data.
    if not isinstance(path, str):
        raise TypeError("manifest file paths must be strings")
    if path.startswith("Payload/"):
        clean = _validate_relative(path)
        if not clean.startswith(prefix):
            raise ValueError(f"manifest file path is outside the app bundle: {path}")
        return clean
    if path.startswith("/"):
        marker = "/Payload/"
        if marker not in path:
            raise ValueError(f"invalid legacy manifest file path: {path}")
        tail = path.split(marker, 1)[1]
        clean = _validate_relative("Payload/" + tail)
        if not clean.startswith(prefix):
            raise ValueError(f"manifest file path is outside the app bundle: {path}")
        return clean
    clean = _validate_relative(path)
    return prefix + clean


def _manifest_paths(manifest: dict, key: str) -> list[str]:
    value = manifest.get(key, [])
    if not isinstance(value, list) or not all(isinstance(p, str) for p in value):
        raise ValueError(f"manifest '{key}' must be a list of strings")
    return value


def verify_output(base: Path, output: Path, manifest_path: Path | None = None) -> None:
    manifest = json.loads(manifest_path.read_text()) if manifest_path else {}
    if not isinstance(manifest, dict):
        raise TypeError("manifest must be a JSON object")
    if manifest_path is not None and manifest.get("input_sha256") != sha256_of(base):
        raise ValueError("base IPA SHA-256 does not match manifest")
    if manifest.get("output_sha256") and manifest["output_sha256"] != sha256_of(output):
        raise ValueError("output IPA SHA-256 does not match manifest")
    with ZipFile(base) as old, ZipFile(output) as new:
        old_names, new_names = _inventory(old), _inventory(new)
        old_dirs = {i.filename.rstrip("/") for i in old.infolist() if i.is_dir()}
        new_dirs = {i.filename.rstrip("/") for i in new.infolist() if i.is_dir()}
        infos = [n for n in old_names if len(PurePosixPath(n).parts) == 3 and n.endswith(".app/Info.plist")]
        if len(infos) != 1:
            raise ValueError("base must contain exactly one Payload app")
        prefix = infos[0].removesuffix("Info.plist")
        if new.testzip() is not None:
            raise ValueError("output ZIP CRC failure")

        added_paths = {_archive_path(p, prefix) for p in _manifest_paths(manifest, "files_added")}
        removed_paths = {_archive_path(p, prefix) for p in _manifest_paths(manifest, "files_removed")}
        modified = {_archive_path(p, prefix) for p in _manifest_paths(manifest, "files_modified")}

        added: set[str] = set()
        for p in added_paths:
            matches = {n for n in new_names if n == p or n.startswith(p.rstrip("/") + "/")}
            if not matches and p not in new_dirs:
                raise ValueError(f"manifest added path is absent from output: {p}")
            added |= matches
        removed: set[str] = set()
        for p in removed_paths:
            matches = {n for n in old_names if n == p or n.startswith(p.rstrip("/") + "/")}
            if not matches and p not in old_dirs:
                raise ValueError(f"manifest removed path is absent from base: {p}")
            removed |= matches

        if any(p not in old_names or p not in new_names for p in modified):
            raise ValueError("manifest modified files are absent from Payload")
        computed_added = new_names - old_names
        computed_removed = old_names - new_names
        if computed_added != added or computed_removed != removed:
            raise ValueError("Payload inventory differs from manifest")

        binary_ops: dict[str, list[dict]] = {}
        for op in manifest.get("patches_applied", []):
            if not isinstance(op, dict):
                raise TypeError("manifest patch entries must be JSON objects")
            if "offsets" in op:
                if op.get("status") != "applied" or not op.get("file"):
                    raise ValueError(f"{op.get('id')}: binary evidence requires an applied manifest with a file path")
                name = _archive_path(op["file"], prefix)
                if name not in modified:
                    raise ValueError(f"{name}: binary edit is not declared modified")
                binary_ops.setdefault(name, []).append(op)
        for name in sorted(old_names & new_names):
            if name in binary_ops:
                before, after = old.read(name), new.read(name)
                expected = bytearray(before)
                for op in binary_ops[name]:
                    replacement = bytes.fromhex(op["after"])
                    windows = op.get("before_by_offset", [op["before"]] * len(op["offsets"]))
                    if len(windows) != len(op["offsets"]):
                        raise ValueError(f"{op['id']}: inconsistent binary evidence")
                    for offset, window in zip(op["offsets"], windows, strict=True):
                        start = int(offset, 16)
                        original = bytes.fromhex(window)
                        if len(original) != len(replacement) or not 0 <= start <= len(expected) - len(original):
                            raise ValueError(f"{op['id']}: invalid binary edit range")
                        if expected[start : start + len(original)] != original:
                            raise ValueError(f"{op['id']}: original bytes differ at {offset}")
                        expected[start : start + len(replacement)] = replacement
                if after != expected:
                    raise ValueError(f"{name}: output binary differs from recorded edits")
            elif name not in modified:
                with old.open(name) as before_file, new.open(name) as after_file:
                    while True:
                        old_chunk = before_file.read(1 << 20)
                        new_chunk = after_file.read(1 << 20)
                        if old_chunk != new_chunk:
                            raise ValueError(f"unexpected file change: {name}")
                        if not old_chunk:
                            break
