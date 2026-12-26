from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from octop.api.routers.asset_review import list_project_model_invocations
from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo
from octop.infra.users.identity import User


def _user(user_id: int) -> User:
    return User(
        id=user_id,
        username=f"model-audit-user-{user_id}",
        role="user",
        display_name=None,
    )


@pytest.mark.asyncio
async def test_model_invocation_audit_api_is_project_scoped(tmp_path: Path) -> None:
    pool = SqlitePool(tmp_path / "model-invocation-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(username="model-audit-owner", password_hash="hash", role="user")
    outsider_id = users.create(username="model-audit-outsider", password_hash="hash", role="user")
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Model audit project",
        project_type="configurable",
    )
    project_id = str(project["project_id"])
    invocation = repo.record_model_invocation(
        project_id=project_id,
        report_id=None,
        actor_user_id=owner_id,
        model_ref="local/model-from-config",
        operation="chapter_generation",
        status="succeeded",
        latency_ms=875,
        input_tokens=12,
        output_tokens=34,
        total_tokens=46,
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))

    result = await list_project_model_invocations(
        project_id=project_id,
        report_id=None,
        limit=100,
        server=server,
        user=_user(owner_id),
    )
    assert [item["invocation_id"] for item in result["items"]] == [
        invocation["invocation_id"]
    ]
    assert result["total"] == 1
    assert result["limit"] == 100

    filtered = await list_project_model_invocations(
        project_id=project_id,
        status="succeeded",
        pricing_status="not_estimated",
        model_ref="local/model-from-config",
        created_after=invocation["created_at"] - 1,
        created_before=invocation["created_at"] + 1,
        limit=1,
        offset=0,
        server=server,
        user=_user(owner_id),
    )
    assert filtered["total"] == 1
    assert filtered["items"][0]["invocation_id"] == invocation["invocation_id"]

    with pytest.raises(HTTPException) as denied:
        await list_project_model_invocations(
            project_id=project_id,
            report_id=None,
            limit=100,
            server=server,
            user=_user(outsider_id),
        )
    assert denied.value.status_code == 404
    pool.close()
