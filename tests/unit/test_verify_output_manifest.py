# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from ipa_forge.manifest import sha256_of
from ipa_forge.verify_output import verify_output


def _write_zip(path: Path, files: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)


def _base_and_output(tmp_path: Path) -> tuple[Path, Path]:
    base = tmp_path / "base.ipa"
    output = tmp_path / "output.ipa"
    _write_zip(base, {"Payload/App.app/Info.plist": b"x", "Payload/App.app/App": b"AAAA"})
    _write_zip(output, {"Payload/App.app/Info.plist": b"x", "Payload/App.app/App": b"BBBB"})
    return base, output


def _write_manifest(tmp_path: Path, base: Path, manifest: dict) -> Path:
    path = tmp_path / "manifest.json"
    payload = {"input_sha256": sha256_of(base), **manifest}
    path.write_text(json.dumps(payload))
    return path


def test_binary_replay_does_not_require_output_sha256(tmp_path: Path) -> None:
    base, output = _base_and_output(tmp_path)
    manifest = _write_manifest(
        tmp_path,
        base,
        {
            "files_modified": ["App"],
            "patches_applied": [
                {
                    "id": "binary",
                    "status": "applied",
                    "file": "App",
                    "offsets": ["0x0"],
                    "before": "41 41 41 41",
                    "after": "42 42 42 42",
                }
            ],
        },
    )
    verify_output(base, output, manifest)


def test_tampered_binary_without_output_hash_still_fails(tmp_path: Path) -> None:
    base, output = _base_and_output(tmp_path)
    _write_zip(output, {"Payload/App.app/Info.plist": b"x", "Payload/App.app/App": b"CCCC"})
    manifest = _write_manifest(
        tmp_path,
        base,
        {
            "files_modified": ["App"],
            "patches_applied": [
                {
                    "id": "binary",
                    "status": "applied",
                    "file": "App",
                    "offsets": ["0x0"],
                    "before": "41 41 41 41",
                    "after": "42 42 42 42",
                }
            ],
        },
    )
    with pytest.raises(ValueError, match="differs from recorded edits"):
        verify_output(base, output, manifest)


def test_added_files_require_output_sha256(tmp_path: Path) -> None:
    base = tmp_path / "base.ipa"
    output = tmp_path / "output.ipa"
    _write_zip(base, {"Payload/App.app/Info.plist": b"x"})
    _write_zip(output, {"Payload/App.app/Info.plist": b"x", "Payload/App.app/new.txt": b"new"})
    manifest = _write_manifest(tmp_path, base, {"files_added": ["new.txt"]})
    with pytest.raises(ValueError, match="output_sha256 is required"):
        verify_output(base, output, manifest)

    manifest = _write_manifest(tmp_path, base, {"files_added": ["new.txt"], "output_sha256": sha256_of(output)})
    verify_output(base, output, manifest)


def test_modified_non_binary_files_require_output_sha256(tmp_path: Path) -> None:
    base = tmp_path / "base.ipa"
    output = tmp_path / "output.ipa"
    _write_zip(base, {"Payload/App.app/Info.plist": b"x"})
    _write_zip(output, {"Payload/App.app/Info.plist": b"changed"})
    manifest = _write_manifest(tmp_path, base, {"files_modified": ["Info.plist"]})
    with pytest.raises(ValueError, match="output_sha256 is required"):
        verify_output(base, output, manifest)

    manifest = _write_manifest(tmp_path, base, {"files_modified": ["Info.plist"], "output_sha256": sha256_of(output)})
    verify_output(base, output, manifest)


def test_wrong_output_sha256_is_rejected(tmp_path: Path) -> None:
    base, output = _base_and_output(tmp_path)
    manifest = _write_manifest(
        tmp_path,
        base,
        {
            "files_modified": ["App"],
            "output_sha256": "0" * 64,
            "patches_applied": [
                {
                    "id": "binary",
                    "status": "applied",
                    "file": "App",
                    "offsets": ["0x0"],
                    "before": "41 41 41 41",
                    "after": "42 42 42 42",
                }
            ],
        },
    )
    with pytest.raises(ValueError, match="output IPA SHA-256"):
        verify_output(base, output, manifest)


def test_non_string_output_sha256_is_rejected(tmp_path: Path) -> None:
    base, output = _base_and_output(tmp_path)
    manifest = _write_manifest(tmp_path, base, {"output_sha256": 123})
    with pytest.raises(ValueError, match="must be a string or null"):
        verify_output(base, output, manifest)
