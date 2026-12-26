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
        response = type(
            "Message",
            (),
            {
                "content": "ok",
                "usage_metadata": {
                    "input_tokens": 12,
                    "output_tokens": 7,
                    "total_tokens": 19,
                },
                "response_metadata": {},
            },
        )()
        model = _Model(response=response)
        request = ModelInvocationRequest(
            model_ref="provider/model",
            operation="unit_test",
            messages=["prompt"],
            timeout_seconds=1,
        )
        result = await ModelInvocationService().invoke(model, request)
        assert result.response is response
        assert result.latency_ms >= 0
        assert result.response_content == "ok"
        assert len(result.response_sha256) == 64
        assert (result.input_tokens, result.output_tokens, result.total_tokens) == (12, 7, 19)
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
        task = asyncio.create_task(
            ModelInvocationService().invoke(_Model(delay=5), request)
        )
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
        {"model_ref": None, "operation": "op", "messages": ["x"], "timeout_seconds": 1},
        {"model_ref": "p/m", "operation": "op", "messages": "not-a-sequence", "timeout_seconds": 1},
        {"model_ref": "p/m", "operation": "op", "messages": ["x"], "timeout_seconds": "1"},
        {"model_ref": "p/m", "operation": "op", "messages": ["x"], "timeout_seconds": 0},
        {"model_ref": "p/m", "operation": "op", "messages": ["x"], "timeout_seconds": float("nan")},
        {"model_ref": "p/m", "operation": "op", "messages": ["x"], "timeout_seconds": float("inf")},
    ],
)
def test_model_invocation_request_rejects_invalid_contract(kwargs) -> None:
    with pytest.raises(ValueError):
        ModelInvocationRequest(**kwargs)


def test_model_invocation_service_normalizes_provider_token_usage_fallback() -> None:
    async def run() -> None:
        response = type("Message", (), {
            "content": "fallback",
            "usage_metadata": None,
            "response_metadata": {
                "token_usage": {
                    "prompt_tokens": "8",
                    "completion_tokens": 3,
                    "total_tokens": 11,
                }
            },
        })()
        result = await ModelInvocationService().invoke(
            _Model(response=response),
            ModelInvocationRequest(
                model_ref="provider/model",
                operation="unit_test",
                messages=["prompt"],
                timeout_seconds=1,
            ),
        )
        assert (result.input_tokens, result.output_tokens, result.total_tokens) == (8, 3, 11)

    asyncio.run(run())


def test_model_invocation_service_ignores_invalid_token_usage_values() -> None:
    async def run() -> None:
        response = type("Message", (), {
            "content": "safe",
            "usage_metadata": {
                "input_tokens": "invalid",
                "output_tokens": -1,
                "total_tokens": True,
            },
            "response_metadata": {},
        })()
        result = await ModelInvocationService().invoke(
            _Model(response=response),
            ModelInvocationRequest(
                model_ref="provider/model",
                operation="unit_test",
                messages=["prompt"],
                timeout_seconds=1,
            ),
        )
        assert (result.input_tokens, result.output_tokens, result.total_tokens) == (None, None, None)

    asyncio.run(run())


def test_model_invocation_service_normalizes_cached_input_usage() -> None:
    async def run() -> None:
        response = type("Message", (), {
            "content": "cached",
            "usage_metadata": {
                "input_tokens": 100, "output_tokens": 20,
                "total_tokens": 120, "cached_input_tokens": 35,
            },
            "response_metadata": {},
        })()
        result = await ModelInvocationService().invoke(
            _Model(response=response),
            ModelInvocationRequest(
                model_ref="provider/model", operation="unit_test",
                messages=["prompt"], timeout_seconds=1,
            ),
        )
        assert result.input_tokens == 100
        assert result.output_tokens == 20
        assert result.cached_input_tokens == 35

    asyncio.run(run())


def test_model_invocation_service_ignores_invalid_cached_input_usage() -> None:
    async def run() -> None:
        response = type("Message", (), {
            "content": "cached",
            "usage_metadata": {
                "input_tokens": 100, "output_tokens": 20,
                "cached_input_tokens": "invalid",
            },
            "response_metadata": {},
        })()
        result = await ModelInvocationService().invoke(
            _Model(response=response),
            ModelInvocationRequest(
                model_ref="provider/model", operation="unit_test",
                messages=["prompt"], timeout_seconds=1,
            ),
        )
        assert result.cached_input_tokens is None

    asyncio.run(run())


def test_model_invocation_service_extracts_provider_neutral_request_id() -> None:
    async def run() -> None:
        response = type("Message", (), {
            "id": "response-id",
            "content": "identified",
            "usage_metadata": {},
            "response_metadata": {"request_id": "metadata-request-id"},
        })()
        result = await ModelInvocationService().invoke(
            _Model(response=response),
            ModelInvocationRequest(
                model_ref="provider/model", operation="unit_test",
                messages=["prompt"], timeout_seconds=1,
            ),
        )
        assert result.provider_request_id == "response-id"

    asyncio.run(run())


def test_model_invocation_service_ignores_non_string_request_identifiers() -> None:
    async def run() -> None:
        response = type("Message", (), {
            "id": None,
            "content": "identified",
            "usage_metadata": {},
            "response_metadata": {"request_id": 123},
        })()
        result = await ModelInvocationService().invoke(
            _Model(response=response),
            ModelInvocationRequest(
                model_ref="provider/model", operation="unit_test",
                messages=["prompt"], timeout_seconds=1,
            ),
        )
        assert result.provider_request_id is None

    asyncio.run(run())
