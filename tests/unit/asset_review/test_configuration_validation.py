"""Tests for the extensible configuration schema registry."""

from __future__ import annotations

import pytest

from octop.infra.asset_review.configuration_validation import (
    ConfigurationSchemaRegistry,
    validate_json_schema,
)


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


def test_registry_reserves_persisted_json_schema_validator_prefix() -> None:
    with pytest.raises(ValueError, match="prefix json-schema"):
        ConfigurationSchemaRegistry().register(
            config_type="custom_type",
            schema_version=1,
            validator_version="json-schema/fake/v1",
            validator=lambda value: [],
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


def test_data_driven_json_schema_validates_nested_business_configuration() -> None:
    schema = {
        "type": "object",
        "required": ["title", "sections"],
        "additionalProperties": False,
        "properties": {
            "title": {"type": "string", "minLength": 2, "maxLength": 80},
            "sections": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "required": ["code", "enabled"],
                    "properties": {
                        "code": {"type": "string", "pattern": "^[A-Z_]+$"},
                        "enabled": {"type": "boolean"},
                    },
                },
            },
        },
    }
    valid = {
        "title": "Valuation report",
        "sections": [{"code": "OVERVIEW", "enabled": True}],
    }
    invalid = {
        "title": "A",
        "sections": [{"code": "invalid-code", "enabled": "yes"}],
        "unexpected": True,
    }

    assert validate_json_schema(valid, schema) == []
    diagnostics = validate_json_schema(invalid, schema)
    assert {item["code"] for item in diagnostics} >= {
        "minLength_violated",
        "pattern_violated",
        "type_mismatch",
        "additional_property_not_allowed",
    }


def test_schema_definition_validator_accepts_dynamic_business_schema() -> None:
    registry = ConfigurationSchemaRegistry()
    result = registry.validate(
        config_type="configuration_schema",
        schema_version=1,
        configuration={
            "target_config_type": "custom_valuation_type",
            "target_schema_version": 3,
            "json_schema": {
                "type": "object",
                "required": ["asset_name"],
                "properties": {"asset_name": {"type": "string"}},
            },
        },
    )

    assert result.passed
    assert result.validator_version == "configuration-schema-validator/1"


def test_schema_definition_rejects_unsupported_keywords_before_publication() -> None:
    registry = ConfigurationSchemaRegistry()
    result = registry.validate(
        config_type="configuration_schema",
        schema_version=1,
        configuration={
            "target_config_type": "custom_type",
            "target_schema_version": 1,
            "json_schema": {
                "type": "object",
                "properties": {"field": {"type": "string", "format": "date"}},
            },
        },
    )

    assert not result.passed
    assert result.diagnostics[0]["code"] == "unsupported_schema_keyword"


@pytest.mark.parametrize(
    "schema",
    [
        {
            "type": "object",
            "required": ["missing"],
            "additionalProperties": False,
        },
        {
            "type": "string",
            "minLength": 10,
            "maxLength": 2,
        },
        {
            "type": "array",
            "minItems": 5,
            "maxItems": 1,
        },
    ],
)
def test_schema_definition_rejects_contradictory_constraints(schema: dict[str, object]) -> None:
    result = ConfigurationSchemaRegistry().validate(
        config_type="configuration_schema",
        schema_version=1,
        configuration={
            "target_config_type": "invalid_schema_type",
            "target_schema_version": 1,
            "json_schema": schema,
        },
    )

    assert not result.passed


def test_schema_definition_cannot_replace_its_own_meta_schema() -> None:
    result = ConfigurationSchemaRegistry().validate(
        config_type="configuration_schema",
        schema_version=1,
        configuration={
            "target_config_type": "configuration_schema",
            "target_schema_version": 2,
            "json_schema": {"type": "object"},
        },
    )

    assert not result.passed
    assert result.diagnostics[0]["code"] == "target_config_type_reserved"


@pytest.mark.parametrize(
    ("instance", "schema", "expected"),
    [
        (True, {"enum": [1]}, False),
        (1, {"enum": [True]}, False),
        (False, {"enum": [0]}, False),
        (0, {"enum": [False]}, False),
        (True, {"enum": [True]}, True),
        (1, {"enum": [1]}, True),
        (1.0, {"enum": [1]}, True),
        ({"value": True}, {"enum": [{"value": 1}]}, False),
    ],
)
def test_json_schema_enum_distinguishes_boolean_and_numeric_values(
    instance: object,
    schema: dict[str, object],
    expected: bool,
) -> None:
    diagnostics = validate_json_schema(instance, schema)
    assert ("enum_mismatch" not in {item["code"] for item in diagnostics}) is expected



@pytest.mark.parametrize(
    ("instance", "expected"),
    [
        ([True, 1], True),
        ([False, 0], True),
        ([1, 1.0], False),
        ([{"a": True}, {"a": 1}], True),
        ([{"a": 1, "b": 2}, {"b": 2, "a": 1}], True),
    ],
)
def test_json_schema_unique_items_uses_json_value_equality(
    instance: list[object],
    expected: bool,
) -> None:
    diagnostics = validate_json_schema(
        instance,
        {"type": "array", "uniqueItems": True},
    )
    has_duplicate_error = "unique_items_violated" in {
        item["code"] for item in diagnostics
    }
    assert has_duplicate_error is expected


@pytest.mark.parametrize(
    ("instance", "expected"),
    [
        (1, True),
        (1.0, True),
        (1.5, False),
        (True, False),
        (-2.0, True),
    ],
)
def test_json_schema_integer_accepts_integral_numbers_but_not_booleans(
    instance: object,
    expected: bool,
) -> None:
    diagnostics = validate_json_schema(instance, {"type": "integer"})
    assert ("type_mismatch" not in {item["code"] for item in diagnostics}) is expected

@pytest.mark.parametrize(
    "pattern",
    [
        r"(a+)+$",
        r"(a|aa)+$",
        r"\1",
        r"(?=a)a",
        "a" * 257,
        r"a*a*b",
        r"a{1,101}",
    ],
)
def test_schema_definition_rejects_unsafe_regular_expression_patterns(
    pattern: str,
) -> None:
    result = ConfigurationSchemaRegistry().validate(
        config_type="configuration_schema",
        schema_version=1,
        configuration={
            "target_config_type": "unsafe_pattern_test",
            "target_schema_version": 1,
            "json_schema": {
                "type": "object",
                "properties": {"field": {"type": "string", "pattern": pattern}},
            },
        },
    )

    assert not result.passed
    assert "unsafe_schema_pattern" in {
        item["code"] for item in result.diagnostics
    }


def test_json_schema_runtime_rejects_unsafe_pattern_without_matching() -> None:
    diagnostics = validate_json_schema(
        "a" * 1000 + "!",
        {"type": "string", "pattern": r"(a+)+$"},
    )

    assert "invalid_schema_pattern" in {item["code"] for item in diagnostics}


def test_schema_definition_accepts_bounded_date_pattern() -> None:
    result = ConfigurationSchemaRegistry().validate(
        config_type="configuration_schema",
        schema_version=1,
        configuration={
            "target_config_type": "date_pattern_test",
            "target_schema_version": 1,
            "json_schema": {
                "type": "object",
                "properties": {
                    "valuation_date": {
                        "type": "string",
                        "pattern": r"^20[0-9]{2}-[0-9]{2}-[0-9]{2}$",
                    }
                },
            },
        },
    )

    assert result.passed

def test_schema_definition_rejects_excessive_nesting() -> None:
    nested: dict[str, object] = {"type": "string"}
    for index in range(66):
        nested = {
            "type": "object",
            "properties": {f"level_{index}": nested},
        }
    result = ConfigurationSchemaRegistry().validate(
        config_type="configuration_schema",
        schema_version=1,
        configuration={
            "target_config_type": "deep_schema",
            "target_schema_version": 1,
            "json_schema": nested,
        },
    )

    assert not result.passed
    assert "schema_depth_exceeded" in {item["code"] for item in result.diagnostics}


def test_json_schema_runtime_rejects_excessive_instance_nesting() -> None:
    schema: dict[str, object] = {"type": "string"}
    instance: object = "leaf"
    for index in range(66):
        key = f"level_{index}"
        schema = {"type": "object", "properties": {key: schema}}
        instance = {key: instance}

    diagnostics = validate_json_schema(instance, schema)

    assert "schema_depth_exceeded" in {item["code"] for item in diagnostics}

@pytest.mark.parametrize(
    "diagnostics",
    [
        [{"code": "bad_severity", "severity": "fatal"}],
        [{"code": "", "severity": "error"}],
        [{"code": "non_json", "severity": "error", "value": object()}],
        [{"code": "non_finite", "severity": "error", "value": float("nan")}],
        [{"code": "large", "severity": "error", "message": "x" * 262145}],
        [{"code": f"too_many_{index}", "severity": "warning"} for index in range(501)],
    ],
)
def test_registry_fails_closed_for_invalid_or_unbounded_plugin_diagnostics(
    diagnostics: list[dict[str, object]],
) -> None:
    registry = ConfigurationSchemaRegistry()
    registry.register(
        config_type="plugin_diagnostics",
        schema_version=1,
        validator_version="plugin-validator/1",
        validator=lambda value: diagnostics,
    )

    result = registry.validate(
        config_type="plugin_diagnostics",
        schema_version=1,
        configuration={},
    )

    assert not result.passed
    assert result.diagnostics == [
        {
            "code": "configuration_validator_contract_error",
            "severity": "error",
            "message": (
                "The validator must return at most 500 JSON-compatible diagnostic "
                "objects with a severity of error, warning, or info."
            ),
        }
    ]


@pytest.mark.parametrize("severity", ["warning", "info"])
def test_registry_allows_bounded_non_error_plugin_diagnostics(severity: str) -> None:
    registry = ConfigurationSchemaRegistry()
    registry.register(
        config_type="plugin_diagnostics",
        schema_version=1,
        validator_version="plugin-validator/1",
        validator=lambda value: [{"code": "advisory", "severity": severity}],
    )

    result = registry.validate(
        config_type="plugin_diagnostics",
        schema_version=1,
        configuration={},
    )

    assert result.passed
    assert result.diagnostics[0]["severity"] == severity
