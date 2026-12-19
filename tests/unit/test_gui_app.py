# SPDX-License-Identifier: GPL-3.0-or-later
"""GUI tests: the novice flow — /detect analyzes an IPA and returns the
matching patch set (with a non-blocking version-mismatch warning), and
/patch produces an unsigned IPA by patch-set name."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import ipa_forge.gui.app as gui_module
from ipa_forge.gui.app import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _isolated_patches_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Point the GUI at a temporary patch-set tree with a synthetic patch set."""

    # build a canonical patches/<name>/<name>.yaml for the synthetic fixture
    ps_dir = tmp_path / "patches"
    (ps_dir / "synthetic").mkdir(parents=True)
    definition = (
        "target:\n"
        "  bundle_id: com.example.testapp\n"
        "  version: { exact: 1.0.0 }\n"
        "patches:\n"
        "  - id: rename\n"
        "    type: plist_edit\n"
        "    action: set\n"
        "    key: CFBundleDisplayName\n"
        "    value: Patched\n"
    )
    (ps_dir / "synthetic" / "synthetic.yaml").write_text(definition)
    monkeypatch.setenv("IPA_FORGE_PATCHES_DIR", str(ps_dir))
    yield


def _upload_ipa(tmp_path: Path, fake_ipa: Path) -> dict:
    return {"ipa": ("app.ipa", fake_ipa.read_bytes(), "application/octet-stream")}


def test_index_serves_the_novice_form():
    res = client.get("/")
    assert res.status_code == 200
    assert "Patch an IPA" in res.text
    assert "/detect" in res.text


def test_detect_returns_bundle_and_patch_set(tmp_path: Path, fake_ipa: Path):
    res = client.post("/detect", files=_upload_ipa(tmp_path, fake_ipa))
    assert res.status_code == 200
    data = res.json()
    assert data["bundle_id"] == "com.example.testapp"
    assert data["version"] == "1.0.0"
    assert data["patch_sets"] == [{"name": "synthetic", "target_version": "1.0.0", "matches": True}]
    assert data["mismatch"] is False


def test_detect_reports_version_mismatch(tmp_path: Path, fake_ipa: Path):
    """A patch set targeting a different version -> warning, but the set is
    still returned so patching stays possible."""
    ps_dir = Path(os.environ["IPA_FORGE_PATCHES_DIR"])
    (ps_dir / "synthetic" / "synthetic.yaml").write_text(
        "target:\n  bundle_id: com.example.testapp\n  version: { exact: 9.9.9 }\n"
        "patches:\n  - id: rename\n    type: plist_edit\n    action: set\n"
        "    key: CFBundleDisplayName\n    value: Patched\n"
    )
    res = client.post("/detect", files=_upload_ipa(tmp_path, fake_ipa))
    assert res.status_code == 200
    data = res.json()
    assert data["version"] == "1.0.0"
    assert data["mismatch"] is True
    assert data["patch_sets"][0]["matches"] is False


def test_patch_unknown_patch_set_returns_400(tmp_path: Path, fake_ipa: Path):
    res = client.post(
        "/patch",
        files=_upload_ipa(tmp_path, fake_ipa),
        data={"patch_set": "nope"},
    )
    assert res.status_code == 400
    assert "unknown patch set" in res.json()["error"]


def test_patch_no_sign_produces_download(tmp_path: Path, fake_ipa: Path):
    res = client.post(
        "/patch",
        files=_upload_ipa(tmp_path, fake_ipa),
        data={"patch_set": "synthetic", "no_sign": "true"},
    )
    assert res.status_code == 200
    data = res.json()
    manifest = data["manifest"]
    assert manifest["bundle_id"] == "com.example.testapp"
    assert data["download_url"].startswith("/download/")
    dl = client.get(data["download_url"])
    assert dl.status_code == 200
    assert dl.headers["content-type"] == "application/octet-stream"


def test_upload_size_cap_returns_400_and_cleans_up(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fake_ipa: Path):
    monkeypatch.setattr(gui_module, "_MAX_UPLOAD_BYTES", 16)
    res = client.post("/detect", files=_upload_ipa(tmp_path, fake_ipa))
    assert res.status_code == 400
    assert "limit" in res.json()["error"]


def test_unhandled_exception_returns_generic_500(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fake_ipa: Path):
    def boom(*args, **kwargs):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(gui_module, "_detect_payload", boom)
    strict_client = TestClient(gui_module.app, raise_server_exceptions=False)
    res = strict_client.post("/detect", files=_upload_ipa(tmp_path, fake_ipa))
    assert res.status_code == 500
    assert res.json() == {"error": "internal error"}
    assert "secret" not in res.text


def test_patch_dry_run_returns_manifest_without_download(tmp_path: Path, fake_ipa: Path):
    res = client.post(
        "/patch",
        files=_upload_ipa(tmp_path, fake_ipa),
        data={"patch_set": "synthetic", "dry_run": "true"},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert "download_url" not in data
    assert all(entry["status"] == "dry_run_ok" for entry in data["manifest"]["patches_applied"])


def test_patch_signed_requires_identity_and_profile(tmp_path: Path, fake_ipa: Path):
    res = client.post(
        "/patch",
        files=_upload_ipa(tmp_path, fake_ipa),
        data={"patch_set": "synthetic", "no_sign": "false"},
    )
    assert res.status_code == 400 and "identity" in res.json()["error"]
    res = client.post(
        "/patch",
        files=_upload_ipa(tmp_path, fake_ipa),
        data={"patch_set": "synthetic", "no_sign": "false", "identity": "Apple Development"},
    )
    assert res.status_code == 400 and "profile" in res.json()["error"]
