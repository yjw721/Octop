"""Canonical, tamper-evident snapshots for versioned asset-review configuration."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
from collections.abc import Mapping
from typing import Any


def _validate_json_value(value: Any, *, path: str = "$") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str):
                raise ValueError(f"configuration snapshot object key at {path} must be a string")
            _validate_json_value(child, path=f"{path}.{key}")
        return
    if isinstance(value, list):
        for index, child in enumerate(value):
            _validate_json_value(child, path=f"{path}[{index}]")
        return
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float) and math.isfinite(value):
        return
    raise ValueError(f"configuration snapshot value at {path} is not finite JSON data")


def _canonical_json(configuration: Mapping[str, Any]) -> str:
    if not isinstance(configuration, Mapping):
        raise ValueError("configuration snapshot content must be an object")
    normalized = dict(configuration)
    _validate_json_value(normalized)
    try:
        return json.dumps(
            normalized,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("configuration snapshot content must be finite JSON data") from exc


def build_configuration_snapshot(
    configuration: Mapping[str, Any], *, schema_version: int
) -> dict[str, Any]:
    """Return a normalized configuration copy and its deterministic SHA-256 digest."""
    if type(schema_version) is not int or schema_version < 1:
        raise ValueError("configuration snapshot schema_version must be a positive integer")
    canonical = _canonical_json(configuration)
    normalized = json.loads(canonical)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return {
        "schema_version": schema_version,
        "configuration": normalized,
        "sha256": digest,
    }


def verify_configuration_snapshot(snapshot: Mapping[str, Any]) -> bool:
    """Verify the schema marker and digest without mutating the supplied snapshot."""
    if not isinstance(snapshot, Mapping):
        return False
    schema_version = snapshot.get("schema_version")
    configuration = snapshot.get("configuration")
    digest = snapshot.get("sha256")
    if (
        type(schema_version) is not int
        or schema_version < 1
        or not isinstance(configuration, Mapping)
        or not isinstance(digest, str)
        or len(digest) != 64
    ):
        return False
    try:
        expected = build_configuration_snapshot(
            configuration,
            schema_version=schema_version,
        )
    except ValueError:
        return False
    return hmac.compare_digest(digest, expected["sha256"])
