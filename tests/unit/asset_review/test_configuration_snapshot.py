"""Tests for canonical configuration snapshots."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from octop.infra.asset_review.configuration_snapshot import (
    build_configuration_snapshot,
    verify_configuration_snapshot,
)


def test_configuration_snapshot_is_deterministic_across_mapping_order() -> None:
    first = build_configuration_snapshot(
        {"template": {"fields": ["A", "B"], "enabled": True}, "version": 2},
        schema_version=1,
    )
    second = build_configuration_snapshot(
        {"version": 2, "template": {"enabled": True, "fields": ["A", "B"]}},
        schema_version=1,
    )

    assert first == second
    assert verify_configuration_snapshot(first)


def test_configuration_snapshot_digest_changes_with_configuration() -> None:
    first = build_configuration_snapshot({"field_code": "FIELD_A"}, schema_version=1)
    second = build_configuration_snapshot({"field_code": "FIELD_B"}, schema_version=1)

    assert first["sha256"] != second["sha256"]


@pytest.mark.parametrize("schema_version", [0, -1, True, 1.5, "1", None])
def test_configuration_snapshot_rejects_invalid_schema_version(
    schema_version: object,
) -> None:
    with pytest.raises(ValueError, match="schema_version"):
        build_configuration_snapshot({}, schema_version=schema_version)


def test_configuration_snapshot_rejects_non_finite_json_values() -> None:
    with pytest.raises(ValueError, match="finite JSON"):
        build_configuration_snapshot({"threshold": float("nan")}, schema_version=1)


def test_configuration_snapshot_verification_detects_tampering() -> None:
    snapshot = build_configuration_snapshot(
        {"business_type": "configured-type", "field_codes": ["FIELD_A"]},
        schema_version=1,
    )
    tampered = copy.deepcopy(snapshot)
    tampered["configuration"]["field_codes"].append("FIELD_B")

    assert not verify_configuration_snapshot(tampered)
    assert verify_configuration_snapshot(snapshot)


@pytest.mark.parametrize(
    "snapshot",
    [
        None,
        {},
        {"schema_version": True, "configuration": {}, "sha256": "0" * 64},
        {"schema_version": 1, "configuration": [], "sha256": "0" * 64},
        {"schema_version": 1, "configuration": {}, "sha256": "invalid"},
    ],
)
def test_configuration_snapshot_verification_rejects_malformed_input(
    snapshot: object,
) -> None:
    assert not verify_configuration_snapshot(snapshot)


@pytest.mark.parametrize(
    "configuration",
    [
        {1: "numeric key"},
        {"nested": {False: "boolean key"}},
        {"tuple": ("not", "a", "JSON", "array")},
        {"set": {"not", "JSON"}},
    ],
)
def test_configuration_snapshot_rejects_non_json_python_values(
    configuration: Any,
) -> None:
    with pytest.raises(ValueError, match="JSON data|key"):
        build_configuration_snapshot(configuration, schema_version=1)
