"""Versioned, configuration-driven model pricing and cost estimation.

Prices are deployment inputs. This module intentionally ships without vendor
or model price defaults and never infers a price from a provider name.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Iterable, Mapping


def _decimal_rate(value: Any, field: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a finite non-negative decimal")
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{field} must be a finite non-negative decimal") from None
    if not parsed.is_finite() or parsed < 0:
        raise ValueError(f"{field} must be a finite non-negative decimal")
    return parsed


def _timestamp(value: Any, field: str, *, optional: bool = False) -> int | None:
    if value is None and optional:
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a non-negative Unix timestamp")
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{field} must be a non-negative Unix timestamp") from None
    if parsed < 0 or str(parsed) != str(value).strip():
        raise ValueError(f"{field} must be a non-negative Unix timestamp")
    return parsed


@dataclass(frozen=True, slots=True)
class ModelPricing:
    model_ref: str
    pricing_version: str
    currency: str
    input_per_million: Decimal
    output_per_million: Decimal
    cached_input_per_million: Decimal | None = None
    effective_from: int = 0
    effective_until: int | None = None

    def __post_init__(self) -> None:
        if not self.model_ref.strip() or "/" not in self.model_ref:
            raise ValueError("model_ref must use provider/model format")
        if not self.pricing_version.strip():
            raise ValueError("pricing_version is required")
        if len(self.currency) != 3 or not self.currency.isalpha() or self.currency.upper() != self.currency:
            raise ValueError("currency must be a three-letter uppercase code")
        if self.effective_from < 0:
            raise ValueError("effective_from cannot be negative")
        if self.effective_until is not None and self.effective_until <= self.effective_from:
            raise ValueError("effective_until must be later than effective_from")
        for name in ("input_per_million", "output_per_million"):
            value = getattr(self, name)
            if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
                raise ValueError(f"{name} must be a finite non-negative Decimal")
        cached = self.cached_input_per_million
        if cached is not None and (
            not isinstance(cached, Decimal) or not cached.is_finite() or cached < 0
        ):
            raise ValueError("cached_input_per_million must be a finite non-negative Decimal")

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "ModelPricing":
        if not isinstance(value, Mapping):
            raise ValueError("pricing entry must be an object")
        return cls(
            model_ref=str(value.get("model_ref") or "").strip(),
            pricing_version=str(value.get("pricing_version") or "").strip(),
            currency=str(value.get("currency") or "").strip(),
            input_per_million=_decimal_rate(value.get("input_per_million"), "input_per_million"),
            output_per_million=_decimal_rate(value.get("output_per_million"), "output_per_million"),
            cached_input_per_million=(
                _decimal_rate(value["cached_input_per_million"], "cached_input_per_million")
                if value.get("cached_input_per_million") is not None else None
            ),
            effective_from=_timestamp(value.get("effective_from", 0), "effective_from"),
            effective_until=_timestamp(value.get("effective_until"), "effective_until", optional=True),
        )

    def is_effective(self, timestamp: int) -> bool:
        return self.effective_from <= timestamp and (
            self.effective_until is None or timestamp < self.effective_until
        )


@dataclass(frozen=True, slots=True)
class ModelCostEstimate:
    model_ref: str
    pricing_version: str
    currency: str
    input_cost: Decimal | None
    output_cost: Decimal | None
    cached_input_cost: Decimal | None
    total_cost: Decimal | None
    usage_complete: bool


class ModelPricingRegistry:
    """Resolve non-overlapping, explicitly configured model price versions."""

    def __init__(self, entries: Iterable[ModelPricing] = ()) -> None:
        self._entries: dict[str, list[ModelPricing]] = {}
        for entry in entries:
            self.register(entry)

    def register(self, entry: ModelPricing) -> None:
        key = entry.model_ref.casefold()
        versions = self._entries.setdefault(key, [])
        if any(item.pricing_version == entry.pricing_version for item in versions):
            raise ValueError("pricing_version already registered for model_ref")
        for item in versions:
            left_end = item.effective_until
            right_end = entry.effective_until
            if (left_end is None or entry.effective_from < left_end) and (
                right_end is None or item.effective_from < right_end
            ):
                raise ValueError("model pricing effective periods must not overlap")
        versions.append(entry)
        versions.sort(key=lambda item: item.effective_from)

    def resolve(self, model_ref: str, *, at: int) -> ModelPricing:
        if not isinstance(at, int) or isinstance(at, bool) or at < 0:
            raise ValueError("at must be a non-negative Unix timestamp")
        matches = [
            item for item in self._entries.get(model_ref.casefold(), [])
            if item.is_effective(at)
        ]
        if len(matches) != 1:
            raise LookupError("no unique effective pricing configured for model_ref")
        return matches[0]

    @classmethod
    def from_config(cls, entries: Iterable[Mapping[str, Any]]) -> "ModelPricingRegistry":
        return cls(ModelPricing.from_mapping(item) for item in entries)


def estimate_model_cost(
    pricing: ModelPricing,
    *,
    input_tokens: int | None,
    output_tokens: int | None,
    cached_input_tokens: int | None = None,
) -> ModelCostEstimate:
    """Estimate cost only from complete, validated usage and explicit pricing."""
    values = (input_tokens, output_tokens, cached_input_tokens)
    for value in values:
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value < 0
        ):
            raise ValueError("token counts must be non-negative integers or None")
    if cached_input_tokens is not None and input_tokens is None:
        raise ValueError("cached_input_tokens requires input_tokens")
    if (
        cached_input_tokens is not None
        and input_tokens is not None
        and cached_input_tokens > input_tokens
    ):
        raise ValueError("cached_input_tokens cannot exceed input_tokens")

    complete = input_tokens is not None and output_tokens is not None
    if not complete:
        return ModelCostEstimate(
            model_ref=pricing.model_ref,
            pricing_version=pricing.pricing_version,
            currency=pricing.currency,
            input_cost=None,
            output_cost=None,
            cached_input_cost=None,
            total_cost=None,
            usage_complete=False,
        )

    cached_rate = pricing.cached_input_per_million
    if cached_input_tokens and cached_rate is None:
        raise ValueError("cached input usage requires an explicit cached-token price")
    cached = cached_input_tokens or 0
    standard_input = input_tokens - cached
    input_cost = (
        Decimal(standard_input) * pricing.input_per_million / Decimal(1_000_000)
    )
    cached_cost = (
        Decimal(cached) * cached_rate / Decimal(1_000_000)
        if cached_rate is not None else Decimal(0)
    )
    output_cost = Decimal(output_tokens) * pricing.output_per_million / Decimal(1_000_000)
    total = (input_cost + cached_cost + output_cost).quantize(
        Decimal("0.00000001"), rounding=ROUND_HALF_UP
    )
    return ModelCostEstimate(
        model_ref=pricing.model_ref,
        pricing_version=pricing.pricing_version,
        currency=pricing.currency,
        input_cost=input_cost.quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP),
        output_cost=output_cost.quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP),
        cached_input_cost=cached_cost.quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP),
        total_cost=total,
        usage_complete=True,
    )
