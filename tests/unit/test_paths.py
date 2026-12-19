# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

from pathlib import Path

import pytest

from ipa_forge.bundle.models import MachOTarget
from ipa_forge.errors import IpaForgeError
from ipa_forge.paths import (
    InvalidPathError,
    app_relative_from_archive_path,
    app_relative_from_filesystem,
    app_relative_from_manifest_path,
    archive_app_name,
    archive_path_for_app_relative,
    normalize_relative,
)


def test_normalize_relative_accepts_and_collapses_safe_paths() -> None:
    assert normalize_relative("Frameworks/Foo.framework/Foo") == "Frameworks/Foo.framework/Foo"
    assert normalize_relative("./a/./b") == "a/b"
    assert normalize_relative("", allow_empty=True) == ""
    assert normalize_relative(".", allow_empty=True) == ""


@pytest.mark.parametrize("bad", ["", ".", "../x", "a/../b", "/abs", "a\\b", "a\0b"])
def test_normalize_relative_rejects_unsafe_paths(bad: str) -> None:
    with pytest.raises(InvalidPathError):
        normalize_relative(bad)
    assert issubclass(InvalidPathError, IpaForgeError)


def test_app_relative_helpers_cover_archive_and_legacy_paths() -> None:
    assert archive_path_for_app_relative("App.app", "Frameworks/Foo") == "Payload/App.app/Frameworks/Foo"
    assert archive_path_for_app_relative("App.app", "") == "Payload/App.app"
    assert app_relative_from_archive_path("Payload/App.app/Frameworks/Foo") == "Frameworks/Foo"
    assert app_relative_from_manifest_path("Frameworks/Foo", "App.app") == "Frameworks/Foo"
    assert app_relative_from_manifest_path("Payload/App.app/Frameworks/Foo", "App.app") == "Frameworks/Foo"
    assert app_relative_from_manifest_path("/tmp/x/Payload/App.app/Frameworks/Foo", "App.app") == "Frameworks/Foo"
    assert archive_app_name("Payload/App.app/") == "App.app"
    target = MachOTarget(Path("/tmp/App"), "Payload/App.app/TestApp", "main", 1)
    assert target.app_relative == "TestApp"


def test_manifest_path_rejects_other_app_traversal_and_outside_filesystem(tmp_path: Path) -> None:
    with pytest.raises(InvalidPathError, match="outside"):
        app_relative_from_manifest_path("Payload/Other.app/Info.plist", "App.app")
    with pytest.raises(InvalidPathError, match="invalid manifest file path"):
        app_relative_from_manifest_path("Payload/App.app/../evil", "App.app")
    with pytest.raises(InvalidPathError, match="legacy"):
        app_relative_from_manifest_path("/tmp/no-marker/Info.plist", "App.app")
    root = tmp_path / "App.app"
    root.mkdir()
    with pytest.raises(InvalidPathError, match="outside"):
        app_relative_from_filesystem(tmp_path / "elsewhere", root)
    assert app_relative_from_filesystem(root / "sub" / "x", root) == "sub/x"
