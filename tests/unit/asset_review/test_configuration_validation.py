"""Tests for the extensible configuration schema registry."""

from __future__ import annotations

import pytest

from octop.infra.asset_review.configuration_validation import ConfigurationSchemaRegistry


def test_registry_resolves_validator_by_type_and_schema_version() -> None:
    registry = ConfigurationSchemaRegistry()
    registry.register(
        config_type="report_template",
        schema_version=2,
        validator_version="template-validator/2",
        validator=lambda value: (
            []
            if isinstance(value.get("sections"), list) and value["sections"]
            else [{"code": "sections_required", "severity": "error"}]
        ),
    )

    passed = registry.validate(
        config_type="report_template",
        schema_version=2,
        configuration={"sections": ["overview"]},
    )
    failed = registry.validate(
        config_type="report_template",
        schema_version=2,
        configuration={"sections": []},
    )

    assert passed.passed
    assert passed.validator_version == "template-validator/2"
    assert not failed.passed
    assert failed.diagnostics[0]["code"] == "sections_required"


def test_registry_fails_closed_for_unregistered_schema() -> None:
    result = ConfigurationSchemaRegistry().validate(
        config_type="unregistered_business_type",
        schema_version=1,
        configuration={},
    )

    assert not result.passed
    assert result.validator_version == "unregistered"
    assert result.diagnostics[0]["code"] == "configuration_schema_not_registered"


def test_registry_rejects_invalid_registration_and_duplicate_keys() -> None:
    registry = ConfigurationSchemaRegistry()
    validator = lambda value: []
    with pytest.raises(ValueError, match="positive integer"):
        registry.register(
            config_type="rule_set",
            schema_version=True,
            validator_version="v1",
            validator=validator,
        )
    registry.register(
        config_type="rule_set",
        schema_version=1,
        validator_version="v1",
        validator=validator,
    )
    with pytest.raises(ValueError, match="already registered"):
        registry.register(
            config_type="rule_set",
            schema_version=1,
            validator_version="v2",
            validator=validator,
        )


def test_registry_supports_explicit_validator_replacement_and_removal() -> None:
    registry = ConfigurationSchemaRegistry()
    registry.register(
        config_type="field_dictionary",
        schema_version=1,
        validator_version="v1",
        validator=lambda value: [{"code": "invalid", "severity": "error"}],
    )
    registry.register(
        config_type="field_dictionary",
        schema_version=1,
        validator_version="v2",
        validator=lambda value: [],
        replace=True,
    )
    result = registry.validate(
        config_type="field_dictionary",
        schema_version=1,
        configuration={},
    )

    assert result.passed
    assert result.validator_version == "v2"
    assert registry.unregister(config_type="field_dictionary", schema_version=1)
    assert not registry.unregister(config_type="field_dictionary", schema_version=1)


def test_registry_treats_only_known_non_error_severities_as_non_blocking() -> None:
    registry = ConfigurationSchemaRegistry()
    registry.register(
        config_type="rule_set",
        schema_version=1,
        validator_version="v1",
        validator=lambda value: [
            {"code": "advisory", "severity": "warning"},
            {"code": "unrecognized", "severity": "critical"},
        ],
    )

    result = registry.validate(
        config_type="rule_set",
        schema_version=1,
        configuration={},
    )

    assert not result.passed


def test_registry_converts_validator_failures_to_safe_diagnostics() -> None:
    def broken_validator(value: dict[str, object]) -> list[dict[str, object]]:
        raise RuntimeError("sensitive implementation detail")

    registry = ConfigurationSchemaRegistry()
    registry.register(
        config_type="calculation_rule",
        schema_version=1,
        validator_version="v1",
        validator=broken_validator,
    )

    result = registry.validate(
        config_type="calculation_rule",
        schema_version=1,
        configuration={},
    )

    assert not result.passed
    assert result.diagnostics[0]["code"] == "configuration_validator_failed"
    assert "sensitive" not in str(result.diagnostics)
