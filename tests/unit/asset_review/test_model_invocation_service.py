from __future__ import annotations

import asyncio

import pytest

from octop.infra.asset_review.model_invocation_service import (
    ModelInvocationRequest,
    ModelInvocationService,
)


class _Model:
    def __init__(self, response=None, *, delay: float = 0) -> None:
        self.response = response
        self.delay = delay
        self.messages = None

    async def ainvoke(self, messages):
        self.messages = messages
        if self.delay:
            await asyncio.sleep(self.delay)
        return self.response


def test_model_invocation_service_returns_response_and_latency() -> None:
    async def run() -> None:
        model = _Model(response={"content": "ok"})
        request = ModelInvocationRequest(
            model_ref="provider/model",
            operation="unit_test",
            messages=["prompt"],
            timeout_seconds=1,
        )
        result = await ModelInvocationService().invoke(model, request)
        assert result.response == {"content": "ok"}
        assert result.latency_ms >= 0
        assert model.messages == ["prompt"]

    asyncio.run(run())


def test_model_invocation_service_propagates_timeout() -> None:
    async def run() -> None:
        request = ModelInvocationRequest(
            model_ref="provider/model",
            operation="unit_test",
            messages=["prompt"],
            timeout_seconds=0.01,
        )
        with pytest.raises(TimeoutError):
            await ModelInvocationService().invoke(_Model(delay=1), request)

    asyncio.run(run())


def test_model_invocation_service_propagates_cancellation() -> None:
    async def run() -> None:
        request = ModelInvocationRequest(
            model_ref="provider/model",
            operation="unit_test",
            messages=["prompt"],
            timeout_seconds=5,
        )
        task = asyncio.create_task(ModelInvocationService().invoke(_Model(delay=5), request))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())


@pytest.mark.parametrize(
    "kwargs",
    [
        {"model_ref": "", "operation": "op", "messages": ["x"], "timeout_seconds": 1},
        {"model_ref": "p/m", "operation": "", "messages": ["x"], "timeout_seconds": 1},
        {"model_ref": "p/m", "operation": "op", "messages": [], "timeout_seconds": 1},
        {"model_ref": "p/m", "operation": "op", "messages": ["x"], "timeout_seconds": 0},
        {"model_ref": "p/m", "operation": "op", "messages": ["x"], "timeout_seconds": float("nan")},
        {"model_ref": "p/m", "operation": "op", "messages": ["x"], "timeout_seconds": float("inf")},
    ],
)
def test_model_invocation_request_rejects_invalid_contract(kwargs) -> None:
    with pytest.raises(ValueError):
        ModelInvocationRequest(**kwargs)
