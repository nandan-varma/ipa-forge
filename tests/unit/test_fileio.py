# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import hashlib
import plistlib
import stat
from pathlib import Path

import pytest

from ipa_forge.bundle.plist import PlistError, write_plist
from ipa_forge.errors import IpaForgeError
from ipa_forge.fileio import atomic_write_bytes, atomic_write_text, sha256_of


def test_atomic_write_text_preserves_mode_and_leaves_no_temp_files(tmp_path: Path) -> None:
    target = tmp_path / "data.txt"
    target.write_text("old")
    target.chmod(0o640)

    atomic_write_text(target, "new")

    assert target.read_text() == "new"
    assert stat.S_IMODE(target.stat().st_mode) == 0o640
    assert [p.name for p in tmp_path.iterdir()] == ["data.txt"]
    assert sha256_of(target) == hashlib.sha256(b"new").hexdigest()


def test_atomic_write_bytes_validator_failure_keeps_destination(tmp_path: Path) -> None:
    target = tmp_path / "data.bin"
    target.write_bytes(b"old")

    def reject(path: Path) -> None:
        assert path.read_bytes() == b"candidate"
        raise ValueError("rejected")

    with pytest.raises(ValueError, match="rejected"):
        atomic_write_bytes(target, b"candidate", validate=reject)
    assert target.read_bytes() == b"old"
    assert [p.name for p in tmp_path.iterdir()] == ["data.bin"]


def test_atomic_write_creates_parents_with_default_mode(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "file.txt"
    atomic_write_text(target, "hello")
    assert target.read_text() == "hello"
    assert stat.S_IMODE(target.stat().st_mode) == 0o644


def test_write_plist_preserves_binary_format_and_mode(tmp_path: Path) -> None:
    path = tmp_path / "Info.plist"
    path.write_bytes(plistlib.dumps({"a": 1}, fmt=plistlib.FMT_BINARY))
    path.chmod(0o644)

    write_plist(path, {"a": 2})

    raw = path.read_bytes()
    assert raw.startswith(b"bplist")
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    assert plistlib.loads(raw) == {"a": 2}


def test_write_plist_preserves_xml_format(tmp_path: Path) -> None:
    path = tmp_path / "Info.plist"
    path.write_bytes(plistlib.dumps({"a": 1}, fmt=plistlib.FMT_XML))
    path.chmod(0o600)

    write_plist(path, {"a": 2})

    raw = path.read_bytes()
    assert raw.startswith(b"<?xml")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert plistlib.loads(raw) == {"a": 2}


def test_domain_errors_share_ipaforge_base() -> None:
    assert issubclass(PlistError, IpaForgeError)
    assert issubclass(PlistError, ValueError)
