"""API access-control tests for institution standard packages."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import HTTPException
from openpyxl import Workbook
from starlette.requests import Request

from octop.api.routers import asset_review
from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo
from octop.infra.users.identity import User


class _Repo:
    def __init__(self) -> None:
        self.packages = {
            "pkg-owner-7": {"package_id": "pkg-owner-7", "owner_user_id": 7},
            "pkg-owner-8": {"package_id": "pkg-owner-8", "owner_user_id": 8},
        }
        self.items = {"item-owner-8": {"item_id": "item-owner-8", "package_id": "pkg-owner-8"}}

    def get_standard_package(self, package_id: str) -> dict[str, Any] | None:
        return self.packages.get(package_id)

    def get_standard_item(self, item_id: str) -> dict[str, Any] | None:
        return self.items.get(item_id)


def _user(user_id: int, role: str = "user") -> User:
    return User(
        id=user_id,
        username=f"user-{user_id}",
        role=role,
        display_name=None,
    )


def test_standard_package_access_is_owner_scoped() -> None:
    repo = cast(AssetReviewRepo, _Repo())

    package = asset_review._standard_package_or_404(repo, "pkg-owner-7", _user(7))
    assert package["owner_user_id"] == 7
    with pytest.raises(HTTPException) as error:
        asset_review._standard_package_or_404(repo, "pkg-owner-8", _user(7))

    assert error.value.status_code == 404
    assert error.value.detail == "standard package not found"


@pytest.mark.parametrize("item_id", ["item-owner-8", "missing-item"])
def test_cross_owner_and_unknown_items_have_identical_not_found_response(
    item_id: str,
) -> None:
    repo = cast(AssetReviewRepo, _Repo())

    with pytest.raises(HTTPException) as error:
        asset_review._standard_item_or_404(repo, item_id, _user(7))

    assert error.value.status_code == 404
    assert error.value.detail == "standard item not found"


def test_admin_can_access_another_owners_standard_item() -> None:
    repo = cast(AssetReviewRepo, _Repo())

    item = asset_review._standard_item_or_404(repo, "item-owner-8", _user(99, role="admin"))

    assert item["package_id"] == "pkg-owner-8"


@pytest.mark.asyncio
async def test_item_event_api_returns_history_and_enforces_owner_scope(tmp_path: Path) -> None:
    pool = SqlitePool(tmp_path / "standard-item-events.sqlite3")
    try:
        run_migrations(pool)
        owner_id = UserRepo(pool).create(
            username="standard-event-owner",
            password_hash="hash",
            role="user",
        )
        repo = AssetReviewRepo(pool)
        package = repo.create_standard_package(
            package_id="01ARZ3NDEKTSV4RRFFQ69G5FAY",
            owner_user_id=owner_id,
            name="Event API standards",
            source_filename="standards.xlsx",
            source_sha256="f" * 64,
            source_storage_key="events/source.xlsx",
            summary={},
            items=[
                {
                    "sheet_name": "Institution Rules",
                    "sheet_role": "professional_rule",
                    "row_number": 3,
                    "item_key": "RULE-API",
                    "payload": {"rule_code": "RULE-API"},
                    "responsibility": [],
                    "source_status": "",
                }
            ],
            created_by=owner_id,
        )
        item = repo.list_standard_package_items(package["package_id"])[0]
        repo.review_standard_item(
            item_id=item["item_id"],
            decision="confirmed",
            comment="API audit test",
            reviewed_by=owner_id,
        )
        server = SimpleNamespace(services=SimpleNamespace(db=pool))

        response = await asset_review.list_standard_item_events(
            item["item_id"],
            server=server,
            user=_user(owner_id),
        )
        assert len(response["items"]) == 1
        assert response["items"][0]["to_state"] == "confirmed"
        assert response["items"][0]["comment"] == "API audit test"

        with pytest.raises(HTTPException) as error:
            await asset_review.list_standard_item_events(
                item["item_id"],
                server=server,
                user=_user(owner_id + 100),
            )
        assert error.value.status_code == 404
        assert error.value.detail == "standard item not found"
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_review_activation_and_package_event_api_enforce_owner_scope(
    tmp_path: Path,
) -> None:
    pool = SqlitePool(tmp_path / "standard-package-lifecycle.sqlite3")
    try:
        run_migrations(pool)
        owner_id = UserRepo(pool).create(
            username="standard-lifecycle-owner",
            password_hash="hash",
            role="user",
        )
        repo = AssetReviewRepo(pool)
        package = repo.create_standard_package(
            package_id="01ARZ3NDEKTSV4RRFFQ69G5FAZ",
            owner_user_id=owner_id,
            name="Lifecycle standards",
            source_filename="standards.xlsx",
            source_sha256="d" * 64,
            source_storage_key="lifecycle/source.xlsx",
            summary={},
            items=[
                {
                    "sheet_name": "02_数据字典",
                    "sheet_role": "dictionary",
                    "canonical_field_code": "FIELD_A",
                    "row_number": 7,
                    "item_key": "字段编码=FIELD_A",
                    "payload": {"标准字段编码（Field Code）": "FIELD_A"},
                    "responsibility": [],
                    "source_status": "待机构确认",
                }
            ],
            created_by=owner_id,
        )
        item = repo.list_standard_package_items(package["package_id"])[0]
        server = SimpleNamespace(services=SimpleNamespace(db=pool))
        review_body = asset_review.StandardItemReview(
            decision="confirmed",
            comment="字段定义和适用口径已确认",
        )

        with pytest.raises(HTTPException) as review_error:
            await asset_review.review_standard_item(
                item["item_id"],
                review_body,
                server=server,
                user=_user(owner_id + 100),
            )
        assert review_error.value.status_code == 404

        reviewed = await asset_review.review_standard_item(
            item["item_id"],
            review_body,
            server=server,
            user=_user(owner_id),
        )
        assert reviewed["item"]["review_state"] == "confirmed"

        with pytest.raises(HTTPException) as activate_error:
            await asset_review.activate_standard_package(
                package["package_id"],
                server=server,
                user=_user(owner_id + 100),
            )
        assert activate_error.value.status_code == 404

        with pytest.raises(HTTPException) as events_error:
            await asset_review.list_standard_package_events(
                package["package_id"],
                server=server,
                user=_user(owner_id + 100),
            )
        assert events_error.value.status_code == 404

        activated = await asset_review.activate_standard_package(
            package["package_id"],
            server=server,
            user=_user(owner_id),
        )
        assert activated["package"]["status"] == "active"

        events = await asset_review.list_standard_package_events(
            package["package_id"],
            server=server,
            user=_user(owner_id),
        )
        assert [event["event_type"] for event in events["items"]] == [
            "activated",
            "imported",
        ]

        with pytest.raises(HTTPException) as immutable_error:
            await asset_review.review_standard_item(
                item["item_id"],
                asset_review.StandardItemReview(decision="rejected", comment="不应再修改"),
                server=server,
                user=_user(owner_id),
            )
        assert immutable_error.value.status_code == 409
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_template_event_api_returns_history_and_enforces_project_owner(
    tmp_path: Path,
) -> None:
    pool = SqlitePool(tmp_path / "template-events.sqlite3")
    try:
        run_migrations(pool)
        owner_id = UserRepo(pool).create(
            username="template-event-owner",
            password_hash="hash",
            role="user",
        )
        repo = AssetReviewRepo(pool)
        project = repo.create_project(
            owner_user_id=owner_id,
            name="Template event project",
            project_type="goodwill_impairment",
        )
        document = repo.create_document(
            project_id=project["project_id"],
            filename="template.docx",
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            byte_size=100,
            sha256="a" * 64,
            storage_key="template/source.docx",
            created_by=owner_id,
            document_id="01ARZ3NDEKTSV4RRFFQ69G5FAV",
        )
        template = repo.create_report_template(
            project_id=project["project_id"],
            source_document_id=document["document_id"],
            template_code="GOODWILL",
            name="商誉减值报告",
            business_type="goodwill_impairment",
            report_type="valuation_report",
            source_sha256=document["sha256"],
            structure={},
            variables=[],
            created_by=owner_id,
        )
        server = SimpleNamespace(services=SimpleNamespace(db=pool))

        response = await asset_review.list_report_template_events(
            template["template_id"],
            server=server,
            user=_user(owner_id),
        )
        assert [event["event_type"] for event in response["items"]] == ["created"]
        assert response["items"][0]["payload"]["variable_count"] == 0

        with pytest.raises(HTTPException) as error:
            await asset_review.list_report_template_events(
                template["template_id"],
                server=server,
                user=_user(owner_id + 100),
            )
        assert error.value.status_code == 404
    finally:
        pool.close()



@pytest.mark.asyncio
async def test_standard_package_api_exposes_server_side_pagination(tmp_path: Path) -> None:
    pool = SqlitePool(tmp_path / "standard-package-pagination.sqlite3")
    try:
        run_migrations(pool)
        owner_id = UserRepo(pool).create(
            username="standard-pagination-owner",
            password_hash="hash",
            role="user",
        )
        repo = AssetReviewRepo(pool)
        packages = []
        for index in range(3):
            packages.append(
                repo.create_standard_package(
                    package_id=f"01ARZ3NDEKTSV4RRFFQ69G5FA{index}",
                    owner_user_id=owner_id,
                    name=f"Pagination standards {index}",
                    source_filename="standards.xlsx",
                    source_sha256=str(index) * 64,
                    source_storage_key=f"pagination/{index}.xlsx",
                    summary={},
                    items=[
                        {
                            "sheet_name": "02_数据字典",
                            "sheet_role": "dictionary",
                            "canonical_field_code": f"FIELD_{index}",
                            "row_number": 2,
                            "item_key": f"字段编码=FIELD_{index}",
                            "payload": {"标准字段编码（Field Code）": f"FIELD_{index}"},
                            "responsibility": [],
                            "source_status": "",
                        },
                        {
                            "sheet_name": "05_CEL审核规则",
                            "sheet_role": "cel_rule",
                            "row_number": 3,
                            "item_key": f"规则ID=RULE_{index}",
                            "payload": {"规则ID": f"RULE_{index}"},
                            "responsibility": [],
                            "source_status": "",
                        },
                    ],
                    created_by=owner_id,
                )
            )
        server = SimpleNamespace(services=SimpleNamespace(db=pool))

        page_one = await asset_review.list_standard_packages(
            limit=2, offset=0, server=server, user=_user(owner_id)
        )
        page_two = await asset_review.list_standard_packages(
            limit=2, offset=2, server=server, user=_user(owner_id)
        )
        assert len(page_one["items"]) == 2
        assert page_one["total"] == 3
        assert page_one["has_more"] is True
        assert len(page_two["items"]) == 1
        assert page_two["has_more"] is False

        detail = await asset_review.get_standard_package(
            packages[0]["package_id"],
            limit=1,
            offset=0,
            server=server,
            user=_user(owner_id),
        )
        assert len(detail["items"]) == 1
        assert detail["total"] == 2
        assert detail["has_more"] is True
        assert detail["items"][0]["item_id"] != (
            await asset_review.get_standard_package(
                packages[0]["package_id"],
                limit=1,
                offset=1,
                server=server,
                user=_user(owner_id),
            )
        )["items"][0]["item_id"]
    finally:
        pool.close()



@pytest.mark.asyncio
async def test_batch_standard_review_api_is_owner_scoped_and_audited(tmp_path: Path) -> None:
    pool = SqlitePool(tmp_path / "standard-batch-review.sqlite3")
    try:
        run_migrations(pool)
        owner_id = UserRepo(pool).create(
            username="standard-batch-review-owner",
            password_hash="hash",
            role="user",
        )
        repo = AssetReviewRepo(pool)
        package = repo.create_standard_package(
            package_id="01ARZ3NDEKTSV4RRFFQ69G5FAY",
            owner_user_id=owner_id,
            name="Batch review standards",
            source_filename="standards.xlsx",
            source_sha256="b" * 64,
            source_storage_key="batch/source.xlsx",
            summary={},
            items=[
                {
                    "sheet_name": "02_数据字典",
                    "sheet_role": "dictionary",
                    "canonical_field_code": "FIELD_A",
                    "row_number": 2,
                    "item_key": "FIELD_A",
                    "payload": {"标准字段编码（Field Code）": "FIELD_A"},
                },
                {
                    "sheet_name": "03_字段映射",
                    "sheet_role": "field_mapping",
                    "row_number": 3,
                    "item_key": "MAP_A",
                    "payload": {"字段映射编码（Mapping Code）": "MAP_A"},
                },
            ],
            created_by=owner_id,
        )
        items = repo.list_standard_package_items(package["package_id"])
        server = SimpleNamespace(services=SimpleNamespace(db=pool))
        body = asset_review.StandardItemsReview(
            item_ids=[item["item_id"] for item in items],
            decision="confirmed",
            comment="批量专业确认",
        )

        with pytest.raises(HTTPException) as error:
            await asset_review.review_standard_items(
                package["package_id"],
                body,
                server=server,
                user=_user(owner_id + 100),
            )
        assert error.value.status_code == 404
        assert all(
            item["review_state"] == "pending"
            for item in repo.list_standard_package_items(package["package_id"])
        )

        response = await asset_review.review_standard_items(
            package["package_id"],
            body,
            server=server,
            user=_user(owner_id),
        )
        assert response["reviewed_count"] == 2
        assert {item["review_state"] for item in response["items"]} == {"confirmed"}
        assert all(
            len(repo.list_standard_item_events(item["item_id"])) == 1
            for item in items
        )
    finally:
        pool.close()



@pytest.mark.asyncio
async def test_standard_package_compare_api_rejects_cross_owner_targets(tmp_path: Path) -> None:
    pool = SqlitePool(tmp_path / "standard-package-compare-api.sqlite3")
    try:
        run_migrations(pool)
        owner_id = UserRepo(pool).create(
            username="standard-compare-owner",
            password_hash="hash",
            role="user",
        )
        other_owner_id = UserRepo(pool).create(
            username="standard-compare-other",
            password_hash="hash",
            role="user",
        )
        repo = AssetReviewRepo(pool)
        base = repo.create_standard_package(
            package_id="01ARZ3NDEKTSV4RRFFQ69G5FA1",
            owner_user_id=owner_id,
            name="Base standards",
            source_filename="base.xlsx",
            source_sha256="a" * 64,
            source_storage_key="compare/base.xlsx",
            summary={},
            items=[],
            created_by=owner_id,
        )
        target = repo.create_standard_package(
            package_id="01ARZ3NDEKTSV4RRFFQ69G5FA2",
            owner_user_id=other_owner_id,
            name="Other owner standards",
            source_filename="other.xlsx",
            source_sha256="b" * 64,
            source_storage_key="compare/other.xlsx",
            summary={},
            items=[],
            created_by=other_owner_id,
        )
        server = SimpleNamespace(services=SimpleNamespace(db=pool))
        with pytest.raises(HTTPException) as error:
            await asset_review.compare_standard_packages(
                base["package_id"],
                against_package_id=target["package_id"],
                server=server,
                user=_user(owner_id),
            )
        assert error.value.status_code == 404
    finally:
        pool.close()



@pytest.mark.asyncio
async def test_standard_workbook_preview_parses_without_creating_a_package() -> None:
    workbook = Workbook()
    dictionary = workbook.active
    dictionary.title = "02_数据字典"
    dictionary.append(["标准字段编码（Field Code）", "字段中文名称", "数据类型"])
    dictionary.append(["FIELD_A", "评估基准日", "日期"])
    output = BytesIO()
    workbook.save(output)
    content = output.getvalue()

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": content, "more_body": False}

    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/asset-review/standards/packages/preview",
            "headers": [(b"content-length", str(len(content)).encode("ascii"))],
        },
        receive,
    )
    server = SimpleNamespace(
        services=SimpleNamespace(config=SimpleNamespace(max_upload_bytes=10 * 1024 * 1024))
    )
    result = await asset_review.preview_standard_workbook(
        request,
        filename_header="institution.xlsx",
        server=server,
        user=_user(7),
    )
    assert result["item_count"] == 1
    assert result["preview_items"][0]["canonical_field_code"] == "FIELD_A"
    assert result["summary"]["profile_schema_version"] == 3
