"""Persistence tests for asset-review project facts."""

from __future__ import annotations

from pathlib import Path

import pytest

from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo


@pytest.fixture
def db(tmp_path: Path) -> SqlitePool:
    pool = SqlitePool(tmp_path / "asset-review.db")
    run_migrations(pool)
    return pool


@pytest.fixture
def owner_id(db: SqlitePool) -> int:
    return UserRepo(db).create(username="asset-review-owner", password_hash="hash", role="user")


def test_asset_review_migration_creates_tables(db: SqlitePool) -> None:
    with db.connect() as conn:
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        version = conn.execute("SELECT version FROM _schema_version").fetchone()[0]
    assert {
        "asset_review_projects",
        "asset_review_fact_versions",
        "asset_review_fact_reviews",
        "asset_review_documents",
    }.issubset(tables)
    assert version == 34


def test_project_fact_versioning_and_review_history(db: SqlitePool, owner_id: int) -> None:
    repo = AssetReviewRepo(db)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="商誉减值测试项目",
        project_type="goodwill_impairment",
        valuation_subject="测试资产组",
        metadata={"template_code": "GOODWILL-01"},
    )
    assert project["metadata"]["template_code"] == "GOODWILL-01"

    first = repo.create_fact_version(
        project_id=project["project_id"],
        field_code="CARRYING_AMOUNT",
        subject_key="CGU-A",
        period_key="2025-12-31",
        value="1200000",
        unit="CNY",
        source_document_id=None,
        source_locator={"sheet": "资产组明细", "row": 8},
        created_by=owner_id,
    )
    second = repo.create_fact_version(
        project_id=project["project_id"],
        field_code="CARRYING_AMOUNT",
        subject_key="CGU-A",
        period_key="2025-12-31",
        value="1250000",
        unit="CNY",
        source_document_id=None,
        source_locator={"sheet": "资产组明细", "row": 9},
        created_by=owner_id,
        fact_key=first["fact_key"],
    )
    assert second["version"] == 2
    assert second["fact_version_id"] != first["fact_version_id"]

    with pytest.raises(ValueError, match="identity unchanged"):
        repo.create_fact_version(
            project_id=project["project_id"],
            field_code="OTHER_FIELD",
            subject_key="CGU-A",
            period_key="2025-12-31",
            value="1250000",
            unit="CNY",
            source_document_id=None,
            source_locator={},
            created_by=owner_id,
            fact_key=first["fact_key"],
        )
    with pytest.raises(ValueError, match="only the current fact version"):
        repo.review_fact(
            fact_version_id=first["fact_version_id"],
            decision="confirmed",
            comment="stale version must not be reviewed",
            reviewed_by=owner_id,
        )

    reviewed = repo.review_fact(
        fact_version_id=second["fact_version_id"],
        decision="confirmed",
        comment="已与原始资料核对",
        reviewed_by=owner_id,
    )
    assert reviewed is not None
    assert reviewed["status"] == "confirmed"
    assert reviewed["review_comment"] == "已与原始资料核对"

    current = repo.list_current_facts(project["project_id"])
    assert len(current) == 1
    assert current[0]["version"] == 2
    assert current[0]["value"] == "1250000"
    assert current[0]["status"] == "confirmed"



def test_project_document_metadata_and_fact_source_scope(db: SqlitePool, owner_id: int) -> None:
    repo = AssetReviewRepo(db)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Source-linked project",
        project_type="custom",
    )
    document = repo.create_document(
        project_id=project["project_id"],
        filename="source.csv",
        media_type="text/csv",
        byte_size=10,
        sha256="a" * 64,
        storage_key="opaque/source.bin",
        created_by=owner_id,
        document_id="01ARZ3NDEKTSV4RRFFQ69G5FAV",
    )
    assert document["document_id"] == "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    assert len(repo.list_documents(project["project_id"])) == 1

    fact = repo.create_fact_version(
        project_id=project["project_id"],
        field_code="SOURCE_TOTAL",
        subject_key="",
        period_key="2025",
        value=100,
        unit="CNY",
        source_document_id=document["document_id"],
        source_locator={"row": 2},
        created_by=owner_id,
    )
    assert fact["source_document_id"] == document["document_id"]

    with pytest.raises(ValueError, match="same project"):
        repo.create_fact_version(
            project_id="another-project",
            field_code="SOURCE_TOTAL",
            subject_key="",
            period_key="2025",
            value=100,
            unit="CNY",
            source_document_id=document["document_id"],
            source_locator={"row": 2},
            created_by=owner_id,
        )



def test_referenced_project_document_cannot_be_deleted(db: SqlitePool, owner_id: int) -> None:
    repo = AssetReviewRepo(db)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Protected source project",
        project_type="custom",
    )
    document = repo.create_document(
        project_id=project["project_id"],
        filename="source.csv",
        media_type="text/csv",
        byte_size=10,
        sha256="b" * 64,
        storage_key="opaque/source.bin",
        created_by=owner_id,
        document_id="01ARZ3NDEKTSV4RRFFQ69G5FAV",
    )
    repo.create_fact_version(
        project_id=project["project_id"],
        field_code="SOURCE_TOTAL",
        subject_key="",
        period_key="2025",
        value=100,
        unit="CNY",
        source_document_id=document["document_id"],
        source_locator={"row": 2},
        created_by=owner_id,
    )
    with pytest.raises(ValueError, match="referenced by project facts"):
        repo.delete_document(document["document_id"])
