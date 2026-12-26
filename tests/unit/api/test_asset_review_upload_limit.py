"""Raw billing request bodies are streamed and capped before full buffering."""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from octop.api.routers.asset_review import (
    _asset_review_max_upload_bytes,
    _read_billing_request_body,
)
from octop.config import DEFAULT_MAX_UPLOAD_MB, upload_mb_to_bytes


class _ChunkedRequest:
    def __init__(self, chunks: list[bytes], *, headers: dict[str, str] | None = None) -> None:
        self.chunks = chunks
        self.headers = headers or {}
        self.consumed = 0

    async def stream(self):
        for chunk in self.chunks:
            self.consumed += 1
            yield chunk


@pytest.mark.asyncio
async def test_billing_request_body_streams_chunks_under_limit() -> None:
    request = _ChunkedRequest([b"abc", b"def"])

    result = await _read_billing_request_body(request, max_bytes=6)

    assert result == b"abcdef"
    assert request.consumed == 2


@pytest.mark.asyncio
async def test_billing_request_body_stops_when_next_chunk_exceeds_limit() -> None:
    request = _ChunkedRequest([b"1234", b"5678", b"ignored"])

    with pytest.raises(HTTPException) as exc_info:
        await _read_billing_request_body(request, max_bytes=6)

    assert exc_info.value.status_code == 413
    assert request.consumed == 2


@pytest.mark.parametrize("max_bytes", [0, -1, True, 1.5, "8", None])
@pytest.mark.asyncio
async def test_billing_request_body_rejects_invalid_limit_before_reading(
    max_bytes: object,
) -> None:
    request = _ChunkedRequest([b"data"])

    with pytest.raises(HTTPException) as exc_info:
        await _read_billing_request_body(request, max_bytes=max_bytes)

    assert exc_info.value.status_code == 503
    assert request.consumed == 0

@pytest.mark.asyncio
async def test_billing_request_body_rejects_declared_oversize_without_streaming() -> None:
    request = _ChunkedRequest([b"ignored"], headers={"content-length": "100"})

    with pytest.raises(HTTPException) as exc_info:
        await _read_billing_request_body(request, max_bytes=8)

    assert exc_info.value.status_code == 413
    assert request.consumed == 0



@pytest.mark.asyncio
async def test_billing_request_body_accepts_zero_padded_content_length() -> None:
    request = _ChunkedRequest([b"data"], headers={"content-length": "0004"})

    result = await _read_billing_request_body(request, max_bytes=4)

    assert result == b"data"
    assert request.consumed == 1

@pytest.mark.asyncio
async def test_billing_request_body_enforces_stream_limit_when_declared_length_is_too_small() -> None:
    request = _ChunkedRequest([b"1234", b"5678"], headers={"content-length": "4"})

    with pytest.raises(HTTPException) as exc_info:
        await _read_billing_request_body(request, max_bytes=6)

    assert exc_info.value.status_code == 413
    assert request.consumed == 2


@pytest.mark.asyncio
async def test_billing_request_body_rejects_malformed_content_length() -> None:
    request = _ChunkedRequest([b"ignored"], headers={"content-length": "8x"})

    with pytest.raises(HTTPException) as exc_info:
        await _read_billing_request_body(request, max_bytes=8)

    assert exc_info.value.status_code == 400
    assert request.consumed == 0


def test_upload_limit_resolution_uses_positive_integer_configuration() -> None:
    from types import SimpleNamespace

    server = SimpleNamespace(services=SimpleNamespace(config=SimpleNamespace(max_upload_bytes=12345)))

    assert _asset_review_max_upload_bytes(server) == 12345


def test_upload_limit_resolution_does_not_treat_boolean_as_integer() -> None:
    from types import SimpleNamespace

    server = SimpleNamespace(services=SimpleNamespace(config=SimpleNamespace(max_upload_bytes=True)))

    assert _asset_review_max_upload_bytes(server) == upload_mb_to_bytes(DEFAULT_MAX_UPLOAD_MB)


def test_upload_limit_resolution_falls_back_for_non_positive_values() -> None:
    from types import SimpleNamespace

    for configured in (None, 0, -1, "4096"):
        server = SimpleNamespace(services=SimpleNamespace(config=SimpleNamespace(max_upload_bytes=configured)))
        assert _asset_review_max_upload_bytes(server) == upload_mb_to_bytes(DEFAULT_MAX_UPLOAD_MB)
