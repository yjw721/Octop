"""Provider-agnostic model invocation service for Asset Review."""

from __future__ import annotations

import asyncio
import hashlib
import math
from dataclasses import dataclass
from typing import Any, Sequence


@dataclass(frozen=True, slots=True)
class ModelInvocationRequest:
    model_ref: str
    operation: str
    messages: Sequence[Any]
    timeout_seconds: float

    def __post_init__(self) -> None:
        if not isinstance(self.model_ref, str) or not self.model_ref.strip():
            raise ValueError("model_ref must be a non-empty string")
        if not isinstance(self.operation, str) or not self.operation.strip():
            raise ValueError("operation must be a non-empty string")
        if (
            not isinstance(self.messages, Sequence)
            or isinstance(self.messages, (str, bytes))
            or not self.messages
        ):
            raise ValueError("messages must be a non-empty message sequence")
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or not math.isfinite(self.timeout_seconds)
            or self.timeout_seconds <= 0
        ):
            raise ValueError("timeout_seconds must be a finite positive number")


@dataclass(frozen=True, slots=True)
class ModelInvocationResult:
    response: Any
    latency_ms: int
    response_content: str
    response_sha256: str
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    cached_input_tokens: int | None = None
    provider_request_id: str | None = None


def _provider_request_id(response: Any) -> str | None:
    """Read only provider-neutral response identifiers; never infer vendor-specific paths."""
    metadata = getattr(response, "response_metadata", None)
    metadata = metadata if isinstance(metadata, dict) else {}
    candidates = (getattr(response, "id", None), metadata.get("id"), metadata.get("request_id"))
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.strip():
            value = candidate.strip()
            return value[:256]
    return None


def _non_negative_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if parsed >= 0 else None


def _usage_value(
    usage: dict[str, Any],
    token_usage: dict[str, Any],
    primary: str,
    fallback: str,
) -> int | None:
    value = usage.get(primary)
    if value is None:
        value = token_usage.get(fallback)
    return _non_negative_int(value)


def _response_usage(response: Any) -> tuple[int | None, int | None, int | None, int | None]:
    usage = getattr(response, "usage_metadata", None)
    if not isinstance(usage, dict):
        usage = {}
    metadata = getattr(response, "response_metadata", None)
    if not isinstance(metadata, dict):
        metadata = {}
    token_usage = metadata.get("token_usage")
    if not isinstance(token_usage, dict):
        token_usage = {}
    return (
        _usage_value(usage, token_usage, "input_tokens", "prompt_tokens"),
        _usage_value(usage, token_usage, "output_tokens", "completion_tokens"),
        _usage_value(usage, token_usage, "total_tokens", "total_tokens"),
        _usage_value(usage, token_usage, "cached_input_tokens", "cached_input_tokens"),
    )


class ModelInvocationService:
    """Execute chat invocations with one bounded, provider-neutral contract."""

    async def invoke(
        self, model: Any, request: ModelInvocationRequest
    ) -> ModelInvocationResult:
        started = asyncio.get_running_loop().time()
        response = await asyncio.wait_for(
            model.ainvoke(list(request.messages)),
            timeout=request.timeout_seconds,
        )
        elapsed_ms = max(
            0, int((asyncio.get_running_loop().time() - started) * 1000)
        )
        response_content = str(getattr(response, "content", "") or "")
        input_tokens, output_tokens, total_tokens, cached_input_tokens = _response_usage(response)
        return ModelInvocationResult(
            response=response,
            latency_ms=elapsed_ms,
            response_content=response_content,
            response_sha256=hashlib.sha256(response_content.encode("utf-8")).hexdigest(),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            cached_input_tokens=cached_input_tokens,
            provider_request_id=_provider_request_id(response),
        )
