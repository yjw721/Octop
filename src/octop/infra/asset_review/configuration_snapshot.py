"""Canonical, tamper-evident snapshots for versioned asset-review configuration."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Mapping
from typing import Any


def _canonical_json(configuration: Mapping[str, Any]) -> str:
    if not isinstance(configuration, Mapping):
        raise ValueError("configuration snapshot content must be an object")
    try:
        return json.dumps(
            configuration,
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
