"""Provider-agnostic model invocation service for Asset Review."""

from __future__ import annotations

import asyncio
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
        if not self.model_ref.strip():
            raise ValueError("model_ref must not be empty")
        if not self.operation.strip():
            raise ValueError("operation must not be empty")
        if not self.messages:
            raise ValueError("messages must not be empty")
        if not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be a finite positive number")


@dataclass(frozen=True, slots=True)
class ModelInvocationResult:
    response: Any
    latency_ms: int


class ModelInvocationService:
    """Execute chat invocations with one bounded, provider-neutral contract."""

    async def invoke(self, model: Any, request: ModelInvocationRequest) -> ModelInvocationResult:
        started = asyncio.get_running_loop().time()
        response = await asyncio.wait_for(
            model.ainvoke(list(request.messages)),
            timeout=request.timeout_seconds,
        )
        elapsed_ms = max(0, int((asyncio.get_running_loop().time() - started) * 1000))
        return ModelInvocationResult(response=response, latency_ms=elapsed_ms)
