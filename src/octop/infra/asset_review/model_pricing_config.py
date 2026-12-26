"""Load deployment-supplied model pricing without embedding vendor defaults."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from octop.infra.asset_review.model_pricing import ModelPricingRegistry

MODEL_PRICING_FILE_ENV = "OCTOP_ASSET_REVIEW_MODEL_PRICING_FILE"
MAX_PRICING_CONFIG_BYTES = 1024 * 1024


def load_model_pricing_registry(
    environ: Mapping[str, str] | None = None,
) -> ModelPricingRegistry | None:
    """Load a bounded JSON pricing file; absent configuration means no estimates."""
    source = os.environ if environ is None else environ
    configured_path = source.get(MODEL_PRICING_FILE_ENV)
    if configured_path is None or not str(configured_path).strip():
        return None
    path = Path(str(configured_path)).expanduser()
    try:
        size = path.stat().st_size
        if size <= 0 or size > MAX_PRICING_CONFIG_BYTES:
            raise ValueError("model pricing configuration file size is invalid")
        raw = path.read_text(encoding="utf-8")
        payload: Any = json.loads(raw)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("model pricing configuration file cannot be read") from exc
    entries = payload.get("entries") if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        raise ValueError("model pricing configuration must contain an entries array")
    if not entries:
        return ModelPricingRegistry()
    return ModelPricingRegistry.from_config(entries)
