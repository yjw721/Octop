"""Raw billing request bodies are streamed and capped before full buffering."""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from octop.api.routers.asset_review import _read_billing_request_body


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


@pytest.mark.asyncio
async def test_billing_request_body_rejects_invalid_limit_before_reading() -> None:
    request = _ChunkedRequest([b"data"])

    with pytest.raises(HTTPException) as exc_info:
        await _read_billing_request_body(request, max_bytes=0)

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
async def test_billing_request_body_rejects_malformed_content_length() -> None:
    request = _ChunkedRequest([b"ignored"], headers={"content-length": "8x"})

    with pytest.raises(HTTPException) as exc_info:
        await _read_billing_request_body(request, max_bytes=8)

    assert exc_info.value.status_code == 400
    assert request.consumed == 0
