"""Extensible, version-aware validators for configurable asset-review metadata."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


ConfigurationValidator = Callable[[dict[str, Any]], list[dict[str, Any]] | None]


@dataclass(frozen=True)
class ConfigurationValidationResult:
    passed: bool
    diagnostics: list[dict[str, Any]]
    validator_version: str


class ConfigurationSchemaRegistry:
    """Resolve validators by metadata type and schema version, without fixed business enums."""

    def __init__(self) -> None:
        self._validators: dict[tuple[str, int], tuple[str, ConfigurationValidator]] = {}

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
        if not isinstance(diagnostics, list) or any(
            not isinstance(item, dict) for item in diagnostics
        ):
            diagnostics = [
                {
                    "code": "configuration_validator_contract_error",
                    "severity": "error",
                    "message": "The validator must return a list of diagnostic objects.",
                }
            ]
        has_errors = any(
            str(item.get("severity", "error")).casefold() not in {"warning", "info"}
            for item in diagnostics
        )
        return ConfigurationValidationResult(
            passed=not has_errors,
            diagnostics=diagnostics,
            validator_version=validator_version,
        )
