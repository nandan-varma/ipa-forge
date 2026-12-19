# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

from ipa_forge.signing.reconcile import reconcile_entitlements


def test_drops_entitlement_not_authorized_by_profile():
    app = {"com.apple.developer.healthkit": True, "get-task-allow": True}
    profile = {"application-identifier": "TEAM.com.example.app", "get-task-allow": True}
    reconciled = reconcile_entitlements(app, profile)
    assert "com.apple.developer.healthkit" not in reconciled
    assert reconciled["get-task-allow"] is True


def test_never_adds_entitlement_the_app_did_not_claim():
    app = {}
    profile = {
        "application-identifier": "TEAM.com.example.app",
        "keychain-access-groups": ["TEAM.*"],
        "aps-environment": "production",
    }
    reconciled = reconcile_entitlements(app, profile)
    assert "aps-environment" not in reconciled
    assert "keychain-access-groups" not in reconciled


def test_application_identifier_and_team_identifier_always_come_from_profile():
    app = {"application-identifier": "OLDTEAM.com.example.app", "com.apple.developer.team-identifier": "OLDTEAM"}
    profile = {
        "application-identifier": "NEWTEAM.com.example.app",
        "com.apple.developer.team-identifier": "NEWTEAM",
    }
    reconciled = reconcile_entitlements(app, profile)
    assert reconciled["application-identifier"] == "NEWTEAM.com.example.app"
    assert reconciled["com.apple.developer.team-identifier"] == "NEWTEAM"


def test_profile_may_authorize_more_than_app_claims():
    app = {"get-task-allow": True}
    profile = {"get-task-allow": True, "aps-environment": "development", "application-identifier": "T.x"}
    reconciled = reconcile_entitlements(app, profile)
    # aps-environment is authorized by the profile but never claimed by the
    # app, so it must not appear -- only entitlements the app actually
    # requested (plus the always-profile-authoritative keys) survive.
    assert reconciled == {"get-task-allow": True, "application-identifier": "T.x"}


def test_wildcard_profile_concretizes_application_identifier():
    profile = {"application-identifier": "TEAM.*", "com.apple.developer.team-identifier": "TEAM"}
    reconciled = reconcile_entitlements({}, profile, "com.example.app")
    assert reconciled["application-identifier"] == "TEAM.com.example.app"
    assert reconciled["com.apple.developer.team-identifier"] == "TEAM"


def test_foreign_team_keychain_group_is_replaced_by_profile_group():
    app = {"keychain-access-groups": ["OLDTEAM.com.example.shared"]}
    profile = {"application-identifier": "TEAM.*", "keychain-access-groups": ["TEAM.*"]}
    reconciled = reconcile_entitlements(app, profile, "com.example.app")
    assert reconciled["keychain-access-groups"] == ["TEAM.com.example.app"]


def test_authorized_keychain_group_is_kept():
    app = {"keychain-access-groups": ["TEAM.com.example.shared"]}
    profile = {"application-identifier": "TEAM.*", "keychain-access-groups": ["TEAM.*"]}
    reconciled = reconcile_entitlements(app, profile, "com.example.app")
    assert reconciled["keychain-access-groups"] == ["TEAM.com.example.shared"]


def test_scalar_values_must_be_authorized_by_the_profile():
    app = {
        "aps-environment": "production",
        "com.apple.developer.associated-domains": "applinks:example.com",
        "get-task-allow": True,
    }
    profile = {
        "aps-environment": "development",
        "com.apple.developer.associated-domains": ["applinks:*.example.com"],
        "get-task-allow": False,
    }
    reconciled = reconcile_entitlements(app, profile)
    assert reconciled == {}


def test_scalar_string_wildcards_and_bools_are_handled():
    app = {
        "aps-environment": "production",
        "com.apple.developer.associated-domains": "applinks:sub.example.com",
        "get-task-allow": False,
    }
    profile = {
        "aps-environment": "*",
        "com.apple.developer.associated-domains": "applinks:*.example.com",
        "get-task-allow": True,
    }
    reconciled = reconcile_entitlements(app, profile)
    assert reconciled == app


def test_dict_entitlements_require_every_app_key_to_be_authorized():
    app = {
        "com.apple.developer.networking.wifi-info": {"nested": {"ok": True, "bad": True}},
    }
    profile_same = {"com.apple.developer.networking.wifi-info": {"nested": {"ok": True, "bad": True}}}
    assert reconcile_entitlements(app, profile_same) == app
    profile_partial = {"com.apple.developer.networking.wifi-info": {"nested": {"ok": True}}}
    assert reconcile_entitlements(app, profile_partial) == {}
    profile_wrong_type = {"com.apple.developer.networking.wifi-info": True}
    assert reconcile_entitlements(app, profile_wrong_type) == {}


def test_bool_and_int_are_not_conflated():
    assert reconcile_entitlements({"flag": True}, {"flag": 1}) == {}
    assert reconcile_entitlements({"flag": 1}, {"flag": True}) == {}
    assert reconcile_entitlements({"count": 2}, {"count": 2}) == {"count": 2}
