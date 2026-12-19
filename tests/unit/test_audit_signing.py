# SPDX-License-Identifier: GPL-3.0-or-later
"""Regression tests for profiles, signing reconciliation, schema/version, and GUI."""

from __future__ import annotations

import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ipa_forge.bundle.models import AppBundle
from ipa_forge.gui import app as gui_app
from ipa_forge.patch.loader import PatchLoadError, load_patch_definition
from ipa_forge.patch.resolver import target_matches
from ipa_forge.patch.schema import PatchDefinition, VersionRange
from ipa_forge.patch.version import compare_versions, parse_version
from ipa_forge.patches import PatchSet
from ipa_forge.signing.profile import (
    ProfileError,
    ProfilePool,
    ProvisioningProfile,
    parse_provisioning_profile,
    validate_identity_matches_profile,
    validate_profile,
)
from ipa_forge.signing.reconcile import reconcile_entitlements


def _profile(pattern: str = "com.example.*", **overrides) -> ProvisioningProfile:
    values = {
        "uuid": "u",
        "name": "n",
        "team_identifier": "TEAM",
        "application_identifier": f"TEAM.{pattern}",
        "expiration_date": datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=1),
        "entitlements": {"application-identifier": f"TEAM.{pattern}", "com.apple.developer.team-identifier": "TEAM"},
    }
    values.update(overrides)
    return ProvisioningProfile(**values)


def test_version_compare_trailing_zeros_and_suffixes() -> None:
    assert compare_versions("1.2", "1.2.0") == 0
    assert compare_versions("1.0.0-beta", "1.0.0") == 0
    assert parse_version("1.0b2") == (1, 0)
    assert parse_version("1.2.3+4") == (1, 2, 3)
    definition = PatchDefinition.model_validate(
        {
            "target": {"bundle_id": "x", "version": {"min": "1.2.0", "max": "2.0.0"}},
            "patches": [{"type": "resource_remove", "id": "x", "path": "a"}],
        }
    )
    bundle = AppBundle(Path("x"), Path("."), {}, "x", "1.2", "1")
    assert target_matches(bundle, definition)
    bundle.version = "2.0"
    assert not target_matches(bundle, definition)


def test_schema_is_strict_and_validates_versions() -> None:
    base = {
        "target": {"bundle_id": "x", "version": {"min": "1.0"}},
        "patches": [{"type": "resource_remove", "id": "a", "path": "x"}],
    }
    with pytest.raises(ValidationError):
        PatchDefinition.model_validate({**base, "unknown": 1})
    with pytest.raises(ValidationError):
        PatchDefinition.model_validate(
            {"target": {"bundle_id": "x", "version": {"exact": "1.0", "min": "2.0"}}, "patches": base["patches"]}
        )
    with pytest.raises(ValidationError):
        PatchDefinition.model_validate(
            {"target": {"bundle_id": "x", "version": {"min": "2.0", "max": "1.0"}}, "patches": base["patches"]}
        )
    with pytest.raises(ValidationError):
        PatchDefinition.model_validate(
            {
                "target": {"bundle_id": "x", "version": {"min": "1.0"}},
                "patches": [{"type": "resource_remove", "id": "a", "path": ""}],
            }
        )
    with pytest.raises(ValidationError):
        PatchDefinition.model_validate(
            {
                "target": {"bundle_id": "x", "version": {"min": "1.0"}},
                "patches": [
                    {
                        "type": "binary_replace",
                        "id": "a",
                        "executable": "App",
                        "pattern": "00",
                        "replacement": "00",
                        "expected_matches": -1,
                    }
                ],
            }
        )


def test_loader_rejects_duplicate_yaml_keys_and_non_utf8(tmp_path: Path) -> None:
    dup = tmp_path / "dup.yaml"
    dup.write_text(
        "target:\n  bundle_id: x\n  version: {exact: '1'}\npatches:\n  - {type: resource_remove, id: a, path: x}\n"
        "patches: []\n"
    )
    with pytest.raises(PatchLoadError, match="duplicate key"):
        load_patch_definition(dup)
    bad = tmp_path / "bad.yaml"
    bad.write_bytes(b"\xff\xfe")
    with pytest.raises(PatchLoadError, match="cannot read"):
        load_patch_definition(bad)


def test_prefix_wildcard_profile_validation_pool_and_concretize() -> None:
    p = _profile("com.example.*")
    validate_profile(p, "com.example.synthetic")
    other = _profile("com.other.*")
    pool = ProfilePool([(other, Path("a")), (p, Path("b"))])
    selected, _ = pool.select_for("com.example.synthetic")
    assert selected.application_identifier == "TEAM.com.example.*"
    with pytest.raises(ProfileError):
        validate_profile(p, "com.other.synthetic")
    with pytest.raises(ProfileError):
        validate_profile(_profile("com.example.app"), "com.example.synthetic")
    ent = reconcile_entitlements({}, p.entitlements, "com.example.synthetic")
    assert ent["application-identifier"] == "TEAM.com.example.synthetic"
    keychain = reconcile_entitlements(
        {"keychain-access-groups": ["OLD.com.example.old"]},
        {"keychain-access-groups": ["TEAM.com.example.*"], "com.apple.developer.team-identifier": "TEAM"},
        "com.example.synthetic",
    )
    assert keychain["keychain-access-groups"] == ["TEAM.com.example.synthetic"]


def test_parse_profile_rejects_bad_field_types(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        "ipa_forge.signing.profile.decode_provisioning_profile",
        lambda _path: {
            "UUID": "u",
            "Name": "n",
            "TeamIdentifier": ["TEAM"],
            "Entitlements": {"application-identifier": "TEAM.x"},
            "ExpirationDate": "not-a-date",
        },
    )
    with pytest.raises(ProfileError, match="ExpirationDate"):
        parse_provisioning_profile(tmp_path / "p.mobileprovision")
    monkeypatch.setattr("ipa_forge.signing.profile.decode_provisioning_profile", lambda _path: [])
    with pytest.raises(ProfileError, match="dictionary"):
        parse_provisioning_profile(tmp_path / "p.mobileprovision")


def test_identity_matches_profile_certificates() -> None:
    cert = b"cert-bytes"
    import hashlib

    sha = hashlib.sha1(cert).hexdigest().upper()
    profile = _profile(raw={"DeveloperCertificates": [cert]})
    validate_identity_matches_profile(profile, sha)
    with pytest.raises(ProfileError, match="not one of the certificates"):
        validate_identity_matches_profile(profile, "0" * 40)
    validate_identity_matches_profile(_profile(raw={}), "0" * 40)


def test_gui_detect_treats_out_of_range_range_patch_as_mismatch(
    monkeypatch: pytest.MonkeyPatch, fake_ipa: Path, tmp_path: Path
) -> None:
    definition = tmp_path / "range.yaml"
    definition.write_text(
        "target:\n  bundle_id: com.example.testapp\n  version: {min: '9.0.0', max: '10.0.0'}\n"
        "patches:\n  - {type: resource_remove, id: r, path: x}\n"
    )
    monkeypatch.setattr(
        gui_app,
        "find_patch_sets_for_bundle",
        lambda _bid: [PatchSet("range", definition, "com.example.testapp", VersionRange(min="9.0.0", max="10.0.0"))],
    )
    client = TestClient(gui_app.app)
    with fake_ipa.open("rb") as fh:
        res = client.post("/detect", files={"ipa": ("a.ipa", fh, "application/octet-stream")})
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["patch_sets"][0]["matches"] is False and data["mismatch"] is True


def test_gui_invalid_regex_and_bad_upload_are_json_errors(fake_ipa: Path, tmp_path: Path) -> None:
    client = TestClient(gui_app.app)
    with fake_ipa.open("rb") as fh:
        res = client.post(
            "/analysis/classdump",
            files={"ipa": ("a.ipa", fh, "application/octet-stream")},
            data={"search": "["},
        )
    assert res.status_code == 400 and "error" in res.json()
    with fake_ipa.open("rb") as fh:
        res = client.post(
            "/analysis/strings",
            files={"ipa": ("a.ipa", fh, "application/octet-stream")},
            data={"search": "["},
        )
    assert res.status_code == 400 and "error" in res.json()
    res = client.post("/detect", files={"ipa": ("bad.ipa", b"not a zip", "application/octet-stream")})
    assert res.status_code == 400 and "error" in res.json()


def test_gui_html_does_not_use_inner_html_for_server_data() -> None:
    html = (Path(__file__).parents[2] / "ipa_forge" / "gui" / "index.html").read_text()
    assert "innerHTML" not in html
    assert "textContent" in html
