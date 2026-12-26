"""Context-local durable workflow identifiers for downstream audit writes."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Iterator

_execution_context: ContextVar[dict[str, str] | None] = ContextVar(
    "asset_review_workflow_execution_context", default=None
)


@contextmanager
def workflow_execution_context(
    *, workflow_run_id: str | None, node_execution_id: str | None
) -> Iterator[None]:
    values = {
        key: value
        for key, value in {
            "workflow_run_id": workflow_run_id,
            "node_execution_id": node_execution_id,
        }.items()
        if isinstance(value, str) and value.strip()
    }
    token: Token[dict[str, str] | None] = _execution_context.set(values or None)
    try:
        yield
    finally:
        _execution_context.reset(token)


def workflow_audit_fields() -> dict[str, str]:
    """Return only durable identifiers; empty for synchronous requests."""
    values = _execution_context.get()
    return dict(values) if values else {}
