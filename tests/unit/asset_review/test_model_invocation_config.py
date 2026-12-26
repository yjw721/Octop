from __future__ import annotations

import pytest

from octop.infra.asset_review.model_invocation_config import (
    DEFAULT_MODEL_TIMEOUT_SECONDS,
    MAX_MODEL_TIMEOUT_SECONDS,
    MIN_MODEL_TIMEOUT_SECONDS,
    MODEL_TIMEOUT_ENV,
    load_model_invocation_settings,
)


def test_model_invocation_timeout_uses_default_when_unset() -> None:
    settings = load_model_invocation_settings({})
    assert settings.timeout_seconds == DEFAULT_MODEL_TIMEOUT_SECONDS


@pytest.mark.parametrize("value", ["45", "45.5", "1", "1800"])
def test_model_invocation_timeout_accepts_configured_values(value: str) -> None:
    settings = load_model_invocation_settings({MODEL_TIMEOUT_ENV: value})
    assert settings.timeout_seconds == float(value)


@pytest.mark.parametrize("value", ["0", "-1", "1800.1", "nan", "inf", "-inf", "invalid"])
def test_model_invocation_timeout_rejects_invalid_values(value: str) -> None:
    with pytest.raises(ValueError, match=MODEL_TIMEOUT_ENV):
        load_model_invocation_settings({MODEL_TIMEOUT_ENV: value})


def test_model_invocation_timeout_bounds_are_explicit() -> None:
    assert MIN_MODEL_TIMEOUT_SECONDS == 1.0
    assert MAX_MODEL_TIMEOUT_SECONDS == 1800.0
