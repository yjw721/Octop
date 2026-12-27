"""Extensible, version-aware validators for configurable asset-review metadata."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


ConfigurationValidator = Callable[[dict[str, Any]], list[dict[str, Any]] | None]


@dataclass(frozen=True)
class ConfigurationValidationResult:
    passed: bool
    diagnostics: list[dict[str, Any]]
    validator_version: str


def _json_values_equal(left: Any, right: Any) -> bool:
    """Compare JSON values using JSON Schema equality (bool is not a number)."""
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is bool and type(right) is bool and left is right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            _json_values_equal(left[key], right[key]) for key in left
        )
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            _json_values_equal(a, b) for a, b in zip(left, right)
        )
    return type(left) is type(right) and left == right


def _pattern_safety_error(pattern: str) -> str | None:
    """Apply a conservative regex subset to prevent pathological backtracking."""
    if len(pattern) > 256:
        return "Schema patterns must not exceed 256 characters."
    if re.search(r"\\[1-9]|\\k<|\(\?", pattern):
        return "Schema patterns cannot use backreferences or regex extensions."
    if re.search(r"\([^)]*(?:[*+]|\{|\|)[^)]*\)(?:[*+?]|\{)", pattern):
        return "Quantified groups with repetition or alternation are not supported."
    quantifiers = re.findall(r"(?<!\\)[*+?]|(?<!\\)\{\d+(?:,\d*)?\}", pattern)
    if len(quantifiers) > 8:
        return "Schema patterns may contain at most eight quantifiers."
    unbounded = len(re.findall(r"(?<!\\)[*+]|(?<!\\)\{\d+,\}", pattern))
    if unbounded > 1:
        return "Schema patterns may contain at most one unbounded quantifier."
    for match in re.finditer(r"\{(\d+)(?:,(\d*))?\}", pattern):
        upper = match.group(2) if match.group(2) is not None else match.group(1)
        if upper and int(upper) > 100:
            return "Bounded schema pattern repetitions cannot exceed 100."
    return None


def validate_json_schema(
    instance: Any,
    schema: dict[str, Any],
    *,
    path: str = "$",
    _depth: int = 0,
) -> list[dict[str, Any]]:
    """Validate a JSON value against the supported, data-driven schema subset."""
    diagnostics: list[dict[str, Any]] = []

    def add(code: str, location: str, message: str) -> None:
        diagnostics.append(
            {
                "code": code,
                "path": location,
                "severity": "error",
                "message": message,
            }
        )

    if _depth > 64:
        add("schema_depth_exceeded", path, "Schema or instance nesting exceeds 64 levels.")
        return diagnostics
    if not isinstance(schema, dict):
        add("invalid_schema", path, "Schema definition must be an object.")
        return diagnostics

    expected = schema.get("type")
    type_map: dict[str, type | tuple[type, ...]] = {
        "object": dict,
        "array": list,
        "string": str,
        "number": (int, float),
        "integer": int,
        "boolean": bool,
        "null": type(None),
    }
    if expected is not None:
        expected_types = expected if isinstance(expected, list) else [expected]
        if not expected_types or any(
            not isinstance(item, str) or item not in type_map for item in expected_types
        ):
            add("invalid_schema_type", path, "Schema contains an unsupported type.")
            return diagnostics
        matches = False
        for item in expected_types:
            python_type = type_map[item]
            if item == "number":
                if isinstance(instance, (int, float)) and not isinstance(instance, bool):
                    matches = True
                    break
                continue
            if item == "integer":
                if (
                    isinstance(instance, (int, float))
                    and not isinstance(instance, bool)
                    and (isinstance(instance, int) or instance.is_integer())
                ):
                    matches = True
                    break
                continue
            if isinstance(instance, python_type):
                matches = True
                break
        if not matches:
            add(
                "type_mismatch",
                path,
                f"Expected {' or '.join(expected_types)}.",
            )
            return diagnostics

    if "enum" in schema:
        allowed = schema["enum"]
        if not isinstance(allowed, list) or not allowed:
            add("invalid_schema_enum", path, "Schema enum must be a non-empty array.")
        elif not any(_json_values_equal(instance, value) for value in allowed):
            add("enum_mismatch", path, "Value is not one of the configured enum values.")

    if isinstance(instance, dict):
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        if not isinstance(properties, dict):
            add("invalid_schema_properties", path, "Schema properties must be an object.")
            properties = {}
        if not isinstance(required, list) or any(
            not isinstance(item, str) for item in required
        ):
            add("invalid_schema_required", path, "Schema required must be a string array.")
            required = []
        for name in required:
            if name not in instance:
                add("required_property_missing", f"{path}.{name}", "Required property is missing.")
        if schema.get("additionalProperties") is False:
            for name in instance:
                if name not in properties:
                    add(
                        "additional_property_not_allowed",
                        f"{path}.{name}",
                        "Property is not declared in the schema.",
                    )
        for name, child_schema in properties.items():
            if name in instance:
                diagnostics.extend(
                    validate_json_schema(
                        instance[name],
                        child_schema,
                        path=f"{path}.{name}",
                        _depth=_depth + 1,
                    )
                )

    if isinstance(instance, list):
        for keyword, comparison in (
            ("minItems", lambda actual, limit: actual >= limit),
            ("maxItems", lambda actual, limit: actual <= limit),
        ):
            if keyword in schema:
                limit = schema[keyword]
                if type(limit) is not int or limit < 0:
                    add(
                        "invalid_schema_constraint",
                        path,
                        f"{keyword} must be a non-negative integer.",
                    )
                elif not comparison(len(instance), limit):
                    add(f"{keyword}_violated", path, f"Array violates {keyword}.")
        if schema.get("uniqueItems") is True:
            has_duplicates = any(
                _json_values_equal(instance[index], instance[previous])
                for index in range(len(instance))
                for previous in range(index)
            )
            if has_duplicates:
                add("unique_items_violated", path, "Array items must be unique.")
        item_schema = schema.get("items")
        if item_schema is not None:
            for index, item in enumerate(instance):
                diagnostics.extend(
                    validate_json_schema(
                        item,
                        item_schema,
                        path=f"{path}[{index}]",
                        _depth=_depth + 1,
                    )
                )

    if isinstance(instance, str):
        for keyword, comparison in (
            ("minLength", lambda actual, limit: actual >= limit),
            ("maxLength", lambda actual, limit: actual <= limit),
        ):
            if keyword in schema:
                limit = schema[keyword]
                if type(limit) is not int or limit < 0:
                    add(
                        "invalid_schema_constraint",
                        path,
                        f"{keyword} must be a non-negative integer.",
                    )
                elif not comparison(len(instance), limit):
                    add(f"{keyword}_violated", path, f"String violates {keyword}.")
        if "pattern" in schema:
            pattern = schema["pattern"]
            if not isinstance(pattern, str):
                add("invalid_schema_pattern", path, "Schema pattern must be a string.")
            else:
                safety_error = _pattern_safety_error(pattern)
                if safety_error is not None:
                    add("invalid_schema_pattern", path, safety_error)
                else:
                    try:
                        if re.search(pattern, instance) is None:
                            add(
                                "pattern_violated",
                                path,
                                "String does not match the configured pattern.",
                            )
                    except re.error:
                        add(
                            "invalid_schema_pattern",
                            path,
                            "Schema pattern is not a valid regular expression.",
                        )

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        for keyword, comparison in (
            ("minimum", lambda actual, limit: actual >= limit),
            ("maximum", lambda actual, limit: actual <= limit),
        ):
            if keyword in schema:
                limit = schema[keyword]
                if type(limit) not in {int, float}:
                    add("invalid_schema_constraint", path, f"{keyword} must be numeric.")
                elif not comparison(instance, limit):
                    add(f"{keyword}_violated", path, f"Number violates {keyword}.")

    return diagnostics


def validate_schema_document(
    schema: Any,
    *,
    path: str = "$schema",
    _depth: int = 0,
) -> list[dict[str, Any]]:
    """Reject unsupported or malformed schema keywords before a schema is published."""
    diagnostics: list[dict[str, Any]] = []
    if _depth > 64:
        return [
            {
                "code": "schema_depth_exceeded",
                "severity": "error",
                "path": path,
                "message": "Schema nesting exceeds 64 levels.",
            }
        ]
    allowed = {
        "type",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "enum",
        "minLength",
        "maxLength",
        "pattern",
        "minimum",
        "maximum",
        "minItems",
        "maxItems",
        "uniqueItems",
        "title",
        "description",
    }
    if not isinstance(schema, dict):
        return [{"code": "invalid_schema", "severity": "error", "path": path}]
    for keyword in schema:
        if keyword not in allowed:
            diagnostics.append(
                {
                    "code": "unsupported_schema_keyword",
                    "severity": "error",
                    "path": path,
                    "keyword": keyword,
                }
            )
    expected = schema.get("type")
    supported_types = {"object", "array", "string", "number", "integer", "boolean", "null"}
    if expected is not None:
        types = expected if isinstance(expected, list) else [expected]
        if not types or any(
            not isinstance(item, str) or item not in supported_types for item in types
        ):
            diagnostics.append(
                {"code": "invalid_schema_type", "severity": "error", "path": path}
            )
    if "properties" in schema:
        properties = schema["properties"]
        if not isinstance(properties, dict):
            diagnostics.append(
                {"code": "invalid_schema_properties", "severity": "error", "path": path}
            )
        else:
            for name, child in properties.items():
                diagnostics.extend(
                    validate_schema_document(
                        child,
                        path=f"{path}.properties.{name}",
                        _depth=_depth + 1,
                    )
                )
    if "required" in schema and (
        not isinstance(schema["required"], list)
        or any(not isinstance(item, str) for item in schema["required"])
        or len(schema["required"]) != len(set(schema["required"]))
    ):
        diagnostics.append(
            {"code": "invalid_schema_required", "severity": "error", "path": path}
        )
    elif (
        schema.get("additionalProperties") is False
        and isinstance(schema.get("properties", {}), dict)
        and not set(schema.get("required", [])).issubset(schema.get("properties", {}))
    ):
        diagnostics.append(
            {
                "code": "schema_required_property_not_declared",
                "severity": "error",
                "path": path,
            }
        )
    if "items" in schema:
        diagnostics.extend(
            validate_schema_document(
                schema["items"],
                path=f"{path}.items",
                _depth=_depth + 1,
            )
        )
    if "additionalProperties" in schema and type(schema["additionalProperties"]) is not bool:
        diagnostics.append(
            {"code": "invalid_schema_additional_properties", "severity": "error", "path": path}
        )
    if "enum" in schema and (
        not isinstance(schema["enum"], list) or not schema["enum"]
    ):
        diagnostics.append(
            {"code": "invalid_schema_enum", "severity": "error", "path": path}
        )
    for minimum_keyword, maximum_keyword in (
        ("minLength", "maxLength"),
        ("minItems", "maxItems"),
        ("minimum", "maximum"),
    ):
        if (
            minimum_keyword in schema
            and maximum_keyword in schema
            and type(schema[minimum_keyword]) in {int, float}
            and type(schema[maximum_keyword]) in {int, float}
            and schema[minimum_keyword] > schema[maximum_keyword]
        ):
            diagnostics.append(
                {"code": "contradictory_schema_constraints", "severity": "error", "path": path}
            )
    for keyword in ("minLength", "maxLength", "minItems", "maxItems"):
        if keyword in schema and (type(schema[keyword]) is not int or schema[keyword] < 0):
            diagnostics.append(
                {"code": "invalid_schema_constraint", "severity": "error", "path": path}
            )
    for keyword in ("minimum", "maximum"):
        if keyword in schema and type(schema[keyword]) not in {int, float}:
            diagnostics.append(
                {"code": "invalid_schema_constraint", "severity": "error", "path": path}
            )
    if "pattern" in schema:
        if not isinstance(schema["pattern"], str):
            diagnostics.append(
                {"code": "invalid_schema_pattern", "severity": "error", "path": path}
            )
        else:
            safety_error = _pattern_safety_error(schema["pattern"])
            if safety_error is not None:
                diagnostics.append(
                    {
                        "code": "unsafe_schema_pattern",
                        "severity": "error",
                        "path": path,
                        "message": safety_error,
                    }
                )
            else:
                try:
                    re.compile(schema["pattern"])
                except re.error:
                    diagnostics.append(
                        {"code": "invalid_schema_pattern", "severity": "error", "path": path}
                    )
    if "uniqueItems" in schema and type(schema["uniqueItems"]) is not bool:
        diagnostics.append(
            {"code": "invalid_schema_unique_items", "severity": "error", "path": path}
        )
    return diagnostics


def validate_schema_definition(configuration: dict[str, Any]) -> list[dict[str, Any]]:
    """Validate the metadata envelope used to register a new business schema."""
    diagnostics: list[dict[str, Any]] = []
    target_type = configuration.get("target_config_type")
    target_version = configuration.get("target_schema_version")
    schema = configuration.get("json_schema")
    if not isinstance(target_type, str) or not target_type.strip():
        diagnostics.append(
            {"code": "target_config_type_required", "severity": "error"}
        )
    elif target_type.strip() == "configuration_schema":
        diagnostics.append(
            {"code": "target_config_type_reserved", "severity": "error"}
        )
    if type(target_version) is not int or target_version < 1:
        diagnostics.append(
            {"code": "target_schema_version_invalid", "severity": "error"}
        )
    if not isinstance(schema, dict) or schema.get("type") != "object":
        diagnostics.append(
            {"code": "json_schema_must_define_object", "severity": "error"}
        )
    else:
        diagnostics.extend(validate_schema_document(schema))
    return diagnostics


class ConfigurationSchemaRegistry:
    """Resolve validators by metadata type and schema version, without fixed business enums."""

    def __init__(self) -> None:
        self._validators: dict[tuple[str, int], tuple[str, ConfigurationValidator]] = {}
        self.register(
            config_type="configuration_schema",
            schema_version=1,
            validator_version="configuration-schema-validator/1",
            validator=validate_schema_definition,
        )

    def has_validator(self, *, config_type: str, schema_version: int) -> bool:
        return (config_type, schema_version) in self._validators

    def register(
        self,
        *,
        config_type: str,
        schema_version: int,
        validator_version: str,
        validator: ConfigurationValidator,
        replace: bool = False,
    ) -> None:
        if not isinstance(config_type, str) or not config_type.strip():
            raise ValueError("configuration type must be a non-empty string")
        if type(schema_version) is not int or schema_version < 1:
            raise ValueError("configuration schema version must be a positive integer")
        if not isinstance(validator_version, str) or not validator_version.strip():
            raise ValueError("validator version must be a non-empty string")
        if validator_version.strip().startswith("json-schema/"):
            raise ValueError("validator version prefix json-schema/ is reserved")
        if not callable(validator):
            raise ValueError("configuration validator must be callable")
        key = (config_type.strip(), schema_version)
        if key in self._validators and not replace:
            raise ValueError("configuration validator is already registered")
        self._validators[key] = (validator_version.strip(), validator)

    def unregister(self, *, config_type: str, schema_version: int) -> bool:
        return self._validators.pop((config_type, schema_version), None) is not None

    def validate(
        self,
        *,
        config_type: str,
        schema_version: int,
        configuration: dict[str, Any],
    ) -> ConfigurationValidationResult:
        key = (config_type, schema_version)
        registered = self._validators.get(key)
        if registered is None:
            return ConfigurationValidationResult(
                passed=False,
                diagnostics=[
                    {
                        "code": "configuration_schema_not_registered",
                        "severity": "error",
                        "message": (
                            "No validator is registered for this configuration type "
                            "and schema version."
                        ),
                    }
                ],
                validator_version="unregistered",
            )
        validator_version, validator = registered
        if not isinstance(configuration, dict):
            diagnostics = [
                {
                    "code": "configuration_must_be_object",
                    "severity": "error",
                    "message": "Configuration content must be a JSON object.",
                }
            ]
            return ConfigurationValidationResult(False, diagnostics, validator_version)
        try:
            json.dumps(
                configuration,
                ensure_ascii=False,
                sort_keys=True,
                allow_nan=False,
            )
        except (TypeError, ValueError):
            diagnostics = [
                {
                    "code": "configuration_not_finite_json",
                    "severity": "error",
                    "message": "Configuration must contain finite JSON-compatible values.",
                }
            ]
            return ConfigurationValidationResult(False, diagnostics, validator_version)
        try:
            diagnostics = validator(configuration) or []
        except Exception:
            diagnostics = [
                {
                    "code": "configuration_validator_failed",
                    "severity": "error",
                    "message": "The registered configuration validator failed unexpectedly.",
                }
            ]
        contract_error = {
            "code": "configuration_validator_contract_error",
            "severity": "error",
            "message": (
                "The validator must return at most 500 JSON-compatible diagnostic "
                "objects with a severity of error, warning, or info."
            ),
        }
        if not isinstance(diagnostics, list) or len(diagnostics) > 500 or any(
            not isinstance(item, dict)
            or any(not isinstance(key, str) for key in item)
            or not isinstance(item.get("code"), str)
            or not item.get("code", "").strip()
            or str(item.get("severity", "error")).casefold()
            not in {"error", "warning", "info"}
            for item in diagnostics
        ):
            diagnostics = [contract_error]
        else:
            try:
                serialized_diagnostics = json.dumps(
                    diagnostics,
                    ensure_ascii=False,
                    sort_keys=True,
                    allow_nan=False,
                )
                if len(serialized_diagnostics.encode("utf-8")) > 262144:
                    raise ValueError("diagnostic payload is too large")
                diagnostics = json.loads(serialized_diagnostics)
            except (TypeError, ValueError):
                diagnostics = [contract_error]
        has_errors = any(
            str(item.get("severity", "error")).casefold() == "error"
            for item in diagnostics
        )
        return ConfigurationValidationResult(
            passed=not has_errors,
            diagnostics=diagnostics,
            validator_version=validator_version,
        )
