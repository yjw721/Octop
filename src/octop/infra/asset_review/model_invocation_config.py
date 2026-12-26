"""Validated, environment-driven model invocation settings."""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass

MODEL_TIMEOUT_ENV = "OCTOP_ASSET_REVIEW_MODEL_TIMEOUT_SECONDS"
DEFAULT_MODEL_TIMEOUT_SECONDS = 150.0
MIN_MODEL_TIMEOUT_SECONDS = 1.0
MAX_MODEL_TIMEOUT_SECONDS = 1800.0


@dataclass(frozen=True, slots=True)
class ModelInvocationSettings:
    timeout_seconds: float


def load_model_invocation_settings(
    environ: Mapping[str, str] | None = None,
) -> ModelInvocationSettings:
    """Load validated settings; invalid operator configuration fails closed."""
    source = os.environ if environ is None else environ
    raw_value = source.get(MODEL_TIMEOUT_ENV)
    if raw_value is None or not str(raw_value).strip():
        timeout_seconds = DEFAULT_MODEL_TIMEOUT_SECONDS
    else:
        try:
            timeout_seconds = float(raw_value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{MODEL_TIMEOUT_ENV} must be a number") from exc

    if (
        not math.isfinite(timeout_seconds)
        or not MIN_MODEL_TIMEOUT_SECONDS <= timeout_seconds <= MAX_MODEL_TIMEOUT_SECONDS
    ):
        raise ValueError(
            f"{MODEL_TIMEOUT_ENV} must be between "
            f"{MIN_MODEL_TIMEOUT_SECONDS:g} and {MAX_MODEL_TIMEOUT_SECONDS:g} seconds"
        )
    return ModelInvocationSettings(timeout_seconds=timeout_seconds)
