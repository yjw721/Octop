"""Repository-level tests for institution standard package review gates."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo


def _repo(tmp_path: Path) -> tuple[SqlitePool, AssetReviewRepo]:
    pool = SqlitePool(tmp_path / "asset-review.sqlite3")
    with pool.connect() as conn:
        conn.executescript(
            """
            CREATE TABLE asset_review_standard_packages (
                package_id TEXT PRIMARY KEY,
                owner_user_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                source_filename TEXT NOT NULL,
                source_sha256 TEXT NOT NULL,
                source_storage_key TEXT NOT NULL,
                import_fingerprint TEXT NOT NULL DEFAULT '',
                version_number INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                summary_json TEXT NOT NULL DEFAULT '{}',
                created_by INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                activated_at INTEGER
            );
            CREATE TABLE asset_review_standard_package_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT NOT NULL UNIQUE,
                package_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                from_status TEXT NOT NULL DEFAULT '',
                to_status TEXT NOT NULL,
                payload_json TEXT NOT NULL DEFAULT '{}',
                actor_user_id INTEGER NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE asset_review_standard_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT NOT NULL UNIQUE,
                item_id TEXT NOT NULL,
                from_state TEXT NOT NULL,
                to_state TEXT NOT NULL,
                comment TEXT NOT NULL DEFAULT '',
                actor_user_id INTEGER NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE UNIQUE INDEX idx_standard_package_import_fingerprint
                ON asset_review_standard_packages(owner_user_id, import_fingerprint)
                WHERE import_fingerprint <> '';
            CREATE UNIQUE INDEX idx_standard_package_owner_version
                ON asset_review_standard_packages(owner_user_id, version_number);
            CREATE UNIQUE INDEX idx_standard_package_single_active
                ON asset_review_standard_packages(owner_user_id)
                WHERE status = 'active';
            CREATE TABLE asset_review_standard_items (
                item_id TEXT PRIMARY KEY,
                package_id TEXT NOT NULL,
                sheet_name TEXT NOT NULL,
                sheet_role TEXT NOT NULL DEFAULT '',
                canonical_field_code TEXT NOT NULL DEFAULT '',
                row_number INTEGER NOT NULL,
                item_key TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                responsibility_json TEXT NOT NULL DEFAULT '[]',
                source_status TEXT NOT NULL DEFAULT '',
                review_state TEXT NOT NULL,
                review_comment TEXT NOT NULL DEFAULT '',
                reviewed_by INTEGER,
                reviewed_at INTEGER,
                technical_state TEXT NOT NULL DEFAULT 'not_applicable'
                    CHECK (technical_state IN ('not_applicable', 'pending', 'passed', 'failed')),
                created_at INTEGER NOT NULL
            );
            """
        )
    return pool, AssetReviewRepo(pool)


def _package(
    pool: SqlitePool, package_id: str, status: str = "draft", owner_user_id: int = 7
) -> None:
    with pool.connect() as conn:
        version = conn.execute(
            "SELECT COALESCE(MAX(version_number), 0) + 1 AS next_version "
            "FROM asset_review_standard_packages WHERE owner_user_id = ?",
            (owner_user_id,),
        ).fetchone()["next_version"]
        conn.execute(
            "INSERT INTO asset_review_standard_packages "
            "(package_id, owner_user_id, name, source_filename, source_sha256, "
            "source_storage_key, status, summary_json, created_by, created_at, version_number) "
            "VALUES (?, ?, ?, 'source.xlsx', 'hash', 'key', ?, '{}', ?, 1, ?)",
            (package_id, owner_user_id, package_id, status, owner_user_id, version),
        )


def _dictionary_item(
    pool: SqlitePool, package_id: str, item_id: str, row_number: int, field_code: str | None
) -> None:
    payload = (
        {"标准字段编码（Field Code）": field_code}
        if field_code is not None
        else {"字段中文名称": "无编码字段"}
    )
    with pool.connect() as conn:
        conn.execute(
            "INSERT INTO asset_review_standard_items "
            "(item_id, package_id, sheet_name, sheet_role, canonical_field_code, "
            "row_number, item_key, payload_json, review_state, created_at) "
            "VALUES (?, ?, '02_数据字典', 'dictionary', ?, ?, ?, ?, 'confirmed', 1)",
            (
                item_id,
                package_id,
                field_code or "",
                row_number,
                f"row:{row_number}",
                json.dumps(payload, ensure_ascii=False),
            ),
        )


def test_import_and_activation_record_package_lifecycle_events(tmp_path: Path) -> None:
    pool, repo = _repo(tmp_path)
    try:
        _package(pool, "pkg-old", "active")
        _package(pool, "pkg-new")
        _dictionary_item(pool, "pkg-new", "item-1", 1, "FIELD_A")

        activated = repo.activate_standard_package("pkg-new", activated_by=7)

        assert activated["status"] == "active"
        new_events = repo.list_standard_package_events("pkg-new")
        old_events = repo.list_standard_package_events("pkg-old")
        assert [event["event_type"] for event in new_events] == ["activated"]
        assert new_events[0]["from_status"] == "draft"
        assert new_events[0]["to_status"] == "active"
        assert new_events[0]["payload"]["archived_package_ids"] == ["pkg-old"]
        assert [event["event_type"] for event in old_events] == ["archived"]
        assert old_events[0]["payload"]["superseded_by"] == "pkg-new"
    finally:
        pool.close()


def test_import_records_package_lifecycle_event(tmp_path: Path) -> None:
    pool, repo = _repo(tmp_path)
    try:
        package = repo.create_standard_package(
            package_id="pkg-imported",
            owner_user_id=7,
            name="Institution standards",
            source_filename="standards.xlsx",
            source_sha256="sha256",
            source_storage_key="pkg-imported/source.xlsx",
            summary={"sheets": 3},
            items=[],
            created_by=7,
        )

        events = repo.list_standard_package_events("pkg-imported")

        assert package["status"] == "draft"
        assert len(events) == 1
        assert events[0]["event_type"] == "imported"
        assert events[0]["from_status"] == ""
        assert events[0]["to_status"] == "draft"
        assert events[0]["payload"]["source_filename"] == "standards.xlsx"
    finally:
        pool.close()


def test_activation_rejects_confirmed_dictionary_row_without_canonical_code(tmp_path: Path) -> None:
    pool, repo = _repo(tmp_path)
    try:
        _package(pool, "pkg-missing-code")
        _dictionary_item(pool, "pkg-missing-code", "item-1", 1, None)

        with pytest.raises(ValueError, match="canonical field code"):
            repo.activate_standard_package("pkg-missing-code", activated_by=7)

        assert repo.get_standard_package("pkg-missing-code")["status"] == "draft"
    finally:
        pool.close()


def test_activation_rejects_duplicate_codes_case_insensitively(tmp_path: Path) -> None:
    pool, repo = _repo(tmp_path)
    try:
        _package(pool, "pkg-duplicate")
        _dictionary_item(pool, "pkg-duplicate", "item-1", 1, "FIELD_A")
        _dictionary_item(pool, "pkg-duplicate", "item-2", 2, "field_a")

        with pytest.raises(ValueError, match="must be unique"):
            repo.activate_standard_package("pkg-duplicate", activated_by=7)

        assert repo.get_standard_package("pkg-duplicate")["status"] == "draft"
    finally:
        pool.close()


def test_activation_archives_previous_package_only_after_validation(tmp_path: Path) -> None:
    pool, repo = _repo(tmp_path)
    try:
        _package(pool, "pkg-old", "active")
        _package(pool, "pkg-new")
        _dictionary_item(pool, "pkg-new", "item-1", 1, "FIELD_A")

        activated = repo.activate_standard_package("pkg-new", activated_by=7)

        assert activated["status"] == "active"
        assert repo.get_standard_package("pkg-old")["status"] == "archived"
    finally:
        pool.close()


@pytest.mark.parametrize("decision", ["pending", "approved", "confirmed; DROP TABLE"])
def test_review_rejects_invalid_decision_before_database_access(
    tmp_path: Path, decision: str
) -> None:
    pool, repo = _repo(tmp_path)
    try:
        with pytest.raises(ValueError, match="review decision"):
            repo.review_standard_item(
                item_id="missing",
                decision=decision,
                comment="",
                reviewed_by=7,
            )
    finally:
        pool.close()


def test_review_requires_reason_for_rejection(tmp_path: Path) -> None:
    pool, repo = _repo(tmp_path)
    try:
        with pytest.raises(ValueError, match="rejection comment"):
            repo.review_standard_item(
                item_id="missing",
                decision="rejected",
                comment="   ",
                reviewed_by=7,
            )
    finally:
        pool.close()


def test_list_standard_packages_isolated_by_owner_and_admin_override(tmp_path: Path) -> None:
    pool, repo = _repo(tmp_path)
    try:
        _package(pool, "pkg-owner-7", owner_user_id=7)
        _package(pool, "pkg-owner-8", owner_user_id=8)

        owner_seven = repo.list_standard_packages(user_id=7)
        owner_eight = repo.list_standard_packages(user_id=8)
        admin_view = repo.list_standard_packages(user_id=99, is_admin=True)

        assert [item["package_id"] for item in owner_seven] == ["pkg-owner-7"]
        assert [item["package_id"] for item in owner_eight] == ["pkg-owner-8"]
        assert {item["package_id"] for item in admin_view} == {
            "pkg-owner-7",
            "pkg-owner-8",
        }
    finally:
        pool.close()


def test_active_package_cannot_be_modified_by_review_endpoint(tmp_path: Path) -> None:
    pool, repo = _repo(tmp_path)
    try:
        _package(pool, "pkg-active", "active")
        with pool.connect() as conn:
            conn.execute(
                "INSERT INTO asset_review_standard_items "
                "(item_id, package_id, sheet_name, row_number, item_key, payload_json, "
                "review_state, created_at) VALUES "
                "('item-active', 'pkg-active', '02_数据字典', 1, 'row:1', '{}', 'pending', 1)"
            )

        with pytest.raises(ValueError, match="only draft"):
            repo.review_standard_item(
                item_id="item-active",
                decision="confirmed",
                comment="",
                reviewed_by=7,
            )

        item = repo.get_standard_item("item-active")
        assert item is not None
        assert item["review_state"] == "pending"
    finally:
        pool.close()


def test_activation_rolls_back_archive_when_lifecycle_event_insert_fails(
    tmp_path: Path,
) -> None:
    pool, repo = _repo(tmp_path)
    try:
        _package(pool, "pkg-old", "active")
        _package(pool, "pkg-new")
        _dictionary_item(pool, "pkg-new", "item-1", 1, "FIELD_A")
        with pool.connect() as conn:
            conn.execute(
                "CREATE TRIGGER reject_activation_event "
                "BEFORE INSERT ON asset_review_standard_package_events "
                "WHEN NEW.event_type = 'activated' "
                "BEGIN SELECT RAISE(ABORT, 'simulated audit failure'); END"
            )

        with pytest.raises(sqlite3.IntegrityError, match="simulated audit failure"):
            repo.activate_standard_package("pkg-new", activated_by=7)

        assert repo.get_standard_package("pkg-old")["status"] == "active"
        assert repo.get_standard_package("pkg-new")["status"] == "draft"
        assert repo.list_standard_package_events("pkg-old") == []
        assert repo.list_standard_package_events("pkg-new") == []
    finally:
        pool.close()


def test_standard_package_persists_and_filters_semantic_sheet_roles(
    tmp_path: Path,
) -> None:
    pool, repo = _repo(tmp_path)
    try:
        repo.create_standard_package(
            package_id="pkg-configured",
            owner_user_id=7,
            name="Configured standards",
            source_filename="institution.xlsx",
            source_sha256="hash",
            source_storage_key="source.xlsx",
            summary={},
            items=[
                {
                    "sheet_name": "Institution Field Catalog",
                    "sheet_role": "dictionary",
                    "canonical_field_code": "ASSET_VALUE",
                    "row_number": 7,
                    "item_key": "字段编码=ASSET_VALUE",
                    "payload": {"Canonical Code": "ASSET_VALUE"},
                    "responsibility": [],
                    "source_status": "",
                },
                {
                    "sheet_name": "Mapping Register",
                    "sheet_role": "field_mapping",
                    "canonical_field_code": "",
                    "row_number": 8,
                    "item_key": "MAP-001",
                    "payload": {"Target Code": "ASSET_VALUE"},
                    "responsibility": [],
                    "source_status": "",
                },
            ],
            created_by=7,
        )

        dictionary = repo.list_standard_package_items("pkg-configured", sheet_role="dictionary")
        mappings = repo.list_standard_package_items("pkg-configured", sheet_role="field_mapping")

        assert len(dictionary) == 1
        assert dictionary[0]["canonical_field_code"] == "ASSET_VALUE"
        assert len(mappings) == 1
        assert mappings[0]["sheet_name"] == "Mapping Register"
    finally:
        pool.close()


def test_item_review_events_are_queryable_in_transition_order(tmp_path: Path) -> None:
    pool, repo = _repo(tmp_path)
    try:
        _package(pool, "pkg-review-events")
        with pool.connect() as conn:
            conn.execute(
                "INSERT INTO asset_review_standard_items "
                "(item_id, package_id, sheet_name, sheet_role, row_number, item_key, "
                "payload_json, review_state, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "item-review-events",
                    "pkg-review-events",
                    "institution_rules",
                    "professional_rule",
                    1,
                    "rule:1",
                    json.dumps({"rule_code": "RULE_A"}),
                    "pending",
                    1,
                ),
            )

        repo.review_standard_item(
            item_id="item-review-events",
            decision="confirmed",
            comment="已核验规则依据",
            reviewed_by=7,
        )
        repo.review_standard_item(
            item_id="item-review-events",
            decision="rejected",
            comment="补充适用范围后重新提交",
            reviewed_by=8,
        )

        events = repo.list_standard_item_events("item-review-events")
        assert [event["from_state"] for event in events] == ["pending", "confirmed"]
        assert [event["to_state"] for event in events] == ["confirmed", "rejected"]
        assert [event["actor_user_id"] for event in events] == [7, 8]
        assert events[0]["comment"] == "已核验规则依据"
    finally:
        pool.close()



def test_activation_rejects_package_with_blocking_import_diagnostics(tmp_path: Path) -> None:
    pool, repo = _repo(tmp_path)
    try:
        _package(pool, "pkg-invalid")
        _dictionary_item(pool, "pkg-invalid", "item-invalid", 1, "FIELD_A")
        with pool.connect() as conn:
            conn.execute(
                "UPDATE asset_review_standard_packages SET summary_json = ? WHERE package_id = ?",
                (json.dumps({"blocking_error_count": 1}), "pkg-invalid"),
            )

        with pytest.raises(ValueError, match="blocking import diagnostics"):
            repo.activate_standard_package("pkg-invalid", activated_by=7)

        assert repo.get_standard_package("pkg-invalid")["status"] == "draft"
    finally:
        pool.close()



def test_import_fingerprint_returns_existing_package_without_duplicate_rows(
    tmp_path: Path,
) -> None:
    pool, repo = _repo(tmp_path)
    try:
        first = repo.create_standard_package(
            package_id="pkg-fingerprint-1",
            owner_user_id=7,
            name="Fingerprint standards",
            source_filename="standards.xlsx",
            source_sha256="a" * 64,
            source_storage_key="fingerprint/first.xlsx",
            summary={"profile_sha256": "profile-a"},
            items=[
                {
                    "sheet_name": "02_数据字典",
                    "sheet_role": "dictionary",
                    "canonical_field_code": "FIELD_A",
                    "row_number": 2,
                    "item_key": "字段编码=FIELD_A",
                    "payload": {"标准字段编码（Field Code）": "FIELD_A"},
                }
            ],
            created_by=7,
            import_fingerprint="fingerprint-a",
        )
        second = repo.create_standard_package(
            package_id="pkg-fingerprint-2",
            owner_user_id=7,
            name="Duplicate upload",
            source_filename="renamed.xlsx",
            source_sha256="a" * 64,
            source_storage_key="fingerprint/second.xlsx",
            summary={"profile_sha256": "profile-a"},
            items=[],
            created_by=7,
            import_fingerprint="fingerprint-a",
        )

        assert second["package_id"] == first["package_id"]
        assert second["source_storage_key"] == "fingerprint/first.xlsx"
        assert repo.count_standard_package_items(first["package_id"]) == 1
        assert repo.get_standard_package_by_fingerprint(
            owner_user_id=7, import_fingerprint="fingerprint-a"
        )["package_id"] == first["package_id"]
    finally:
        pool.close()


def test_activation_rejects_pending_or_rejected_standard_items(tmp_path: Path) -> None:
    pool, repo = _repo(tmp_path)
    try:
        _package(pool, "pkg-pending")
        _dictionary_item(pool, "pkg-pending", "item-confirmed", 1, "FIELD_A")
        with pool.connect() as conn:
            conn.execute(
                "INSERT INTO asset_review_standard_items "
                "(item_id, package_id, sheet_name, sheet_role, row_number, item_key, "
                "payload_json, review_state, created_at) "
                "VALUES ('item-pending', 'pkg-pending', '05_CEL审核规则', 'cel_rule', "
                "2, 'RULE_1', '{}', 'pending', 1)"
            )
        with pytest.raises(ValueError, match="1 item\(s\) are still pending"):
            repo.activate_standard_package("pkg-pending", activated_by=7)

        repo.review_standard_item(
            item_id="item-pending",
            decision="rejected",
            comment="补充规则依据",
            reviewed_by=7,
        )
        with pytest.raises(ValueError, match="1 item\(s\) remain rejected"):
            repo.activate_standard_package("pkg-pending", activated_by=7)
        assert repo.get_standard_package("pkg-pending")["status"] == "draft"
    finally:
        pool.close()


def test_standard_package_and_item_lists_are_server_paginated(tmp_path: Path) -> None:
    pool, repo = _repo(tmp_path)
    try:
        for index in range(3):
            _package(pool, f"pkg-page-{index}")
        page_one = repo.list_standard_packages_page(user_id=7, limit=2, offset=0)
        page_two = repo.list_standard_packages_page(user_id=7, limit=2, offset=2)
        assert len(page_one["items"]) == 2
        assert page_one["total"] == 3
        assert page_one["has_more"] is True
        assert len(page_two["items"]) == 1
        assert page_two["has_more"] is False

        _dictionary_item(pool, "pkg-page-0", "item-page-1", 1, "FIELD_A")
        _dictionary_item(pool, "pkg-page-0", "item-page-2", 2, "FIELD_B")
        first_items = repo.list_standard_package_items(
            "pkg-page-0", sheet_role="dictionary", limit=1, offset=0
        )
        second_items = repo.list_standard_package_items(
            "pkg-page-0", sheet_role="dictionary", limit=1, offset=1
        )
        assert first_items[0]["item_id"] != second_items[0]["item_id"]
        assert repo.count_standard_package_items("pkg-page-0", sheet_role="dictionary") == 2
    finally:
        pool.close()



def test_batch_review_is_atomic_and_records_per_item_events(tmp_path: Path) -> None:
    pool, repo = _repo(tmp_path)
    try:
        _package(pool, "pkg-batch-review")
        with pool.connect() as conn:
            conn.executemany(
                "INSERT INTO asset_review_standard_items "
                "(item_id, package_id, sheet_name, sheet_role, row_number, item_key, "
                "payload_json, review_state, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, '{}', 'pending', 1)",
                [
                    ("item-batch-a", "pkg-batch-review", "02_数据字典", "dictionary", 2, "FIELD_A"),
                    ("item-batch-b", "pkg-batch-review", "03_字段映射", "field_mapping", 3, "MAP_A"),
                ],
            )
        reviewed = repo.review_standard_items(
            package_id="pkg-batch-review",
            item_ids=["item-batch-a", "item-batch-b"],
            decision="confirmed",
            comment="批量确认",
            reviewed_by=7,
        )
        assert [item["review_state"] for item in reviewed] == ["confirmed", "confirmed"]
        assert len(repo.list_standard_item_events("item-batch-a")) == 1
        assert len(repo.list_standard_item_events("item-batch-b")) == 1

        with pytest.raises(ValueError, match="must be unique"):
            repo.review_standard_items(
                package_id="pkg-batch-review",
                item_ids=["item-batch-a", "item-batch-a"],
                decision="rejected",
                comment="重复 ID",
                reviewed_by=7,
            )
        assert repo.get_standard_item("item-batch-a")["review_state"] == "confirmed"
    finally:
        pool.close()


def test_batch_review_rejects_cross_package_ids_without_partial_changes(tmp_path: Path) -> None:
    pool, repo = _repo(tmp_path)
    try:
        _package(pool, "pkg-batch-owner")
        _package(pool, "pkg-batch-other", owner_user_id=8)
        with pool.connect() as conn:
            conn.executemany(
                "INSERT INTO asset_review_standard_items "
                "(item_id, package_id, sheet_name, row_number, item_key, payload_json, "
                "review_state, created_at) VALUES (?, ?, ?, ?, ?, '{}', 'pending', 1)",
                [
                    ("item-in-package", "pkg-batch-owner", "dictionary", 1, "FIELD_A"),
                    ("item-outside", "pkg-batch-other", "dictionary", 1, "FIELD_B"),
                ],
            )
        with pytest.raises(LookupError, match="not found in this package"):
            repo.review_standard_items(
                package_id="pkg-batch-owner",
                item_ids=["item-in-package", "item-outside"],
                decision="confirmed",
                comment="批量确认",
                reviewed_by=7,
            )
        assert repo.get_standard_item("item-in-package")["review_state"] == "pending"
        assert repo.list_standard_item_events("item-in-package") == []
    finally:
        pool.close()



def test_standard_package_versions_increment_per_owner_and_not_across_owners(
    tmp_path: Path,
) -> None:
    pool, repo = _repo(tmp_path)
    try:
        first = repo.create_standard_package(
            package_id="pkg-version-1",
            owner_user_id=7,
            name="Version one",
            source_filename="one.xlsx",
            source_sha256="1" * 64,
            source_storage_key="version/one.xlsx",
            summary={},
            items=[],
            created_by=7,
        )
        second = repo.create_standard_package(
            package_id="pkg-version-2",
            owner_user_id=7,
            name="Version two",
            source_filename="two.xlsx",
            source_sha256="2" * 64,
            source_storage_key="version/two.xlsx",
            summary={},
            items=[],
            created_by=7,
        )
        other_owner = repo.create_standard_package(
            package_id="pkg-version-other",
            owner_user_id=8,
            name="Other owner version one",
            source_filename="other.xlsx",
            source_sha256="3" * 64,
            source_storage_key="version/other.xlsx",
            summary={},
            items=[],
            created_by=8,
        )
        assert first["version_number"] == 1
        assert second["version_number"] == 2
        assert other_owner["version_number"] == 1
    finally:
        pool.close()



def test_standard_package_comparison_uses_role_and_stable_item_identity(tmp_path: Path) -> None:
    pool, repo = _repo(tmp_path)
    try:
        _package(pool, "pkg-compare-base")
        _package(pool, "pkg-compare-target")
        with pool.connect() as conn:
            conn.executemany(
                "INSERT INTO asset_review_standard_items "
                "(item_id, package_id, sheet_name, sheet_role, canonical_field_code, "
                "row_number, item_key, payload_json, source_status, review_state, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 1)",
                [
                    ("base-unchanged", "pkg-compare-base", "02_数据字典", "dictionary", "FIELD_A", 2, "FIELD_A", '{"name":"A"}', "pending"),
                    ("base-changed", "pkg-compare-base", "02_数据字典", "dictionary", "FIELD_B", 3, "FIELD_B", '{"name":"B"}', "pending"),
                    ("base-removed", "pkg-compare-base", "03_字段映射", "", "", 4, "MAP_OLD", '{"target":"FIELD_A"}', "pending"),
                    ("target-unchanged", "pkg-compare-target", "02_数据字典", "dictionary", "FIELD_A", 2, "FIELD_A", '{"name":"A"}', "pending"),
                    ("target-changed", "pkg-compare-target", "02_数据字典", "dictionary", "FIELD_B", 3, "FIELD_B", '{"name":"B2"}', "pending"),
                    ("target-added", "pkg-compare-target", "03_字段映射", "", "", 5, "MAP_NEW", '{"target":"FIELD_A"}', "pending"),
                ],
            )
        result = repo.compare_standard_packages("pkg-compare-base", "pkg-compare-target")
        assert result["added_count"] == 1
        assert result["removed_count"] == 1
        assert result["changed_count"] == 1
        assert result["unchanged_count"] == 1
        assert result["added"][0]["item_key"] == "MAP_NEW"
        assert result["removed"][0]["item_key"] == "MAP_OLD"
        assert result["changed"][0]["before"]["item_key"] == "FIELD_B"
        assert result["changed"][0]["after"]["payload"] == {"name": "B2"}
    finally:
        pool.close()



def test_concurrent_standard_package_activation_keeps_one_active_version(
    tmp_path: Path,
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    pool, repo = _repo(tmp_path)
    try:
        _package(pool, "pkg-active-a")
        _package(pool, "pkg-active-b")
        _dictionary_item(pool, "pkg-active-a", "item-active-a", 1, "FIELD_A")
        _dictionary_item(pool, "pkg-active-b", "item-active-b", 1, "FIELD_B")

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(
                executor.map(
                    lambda package_id: repo.activate_standard_package(
                        package_id, activated_by=7
                    ),
                    ["pkg-active-a", "pkg-active-b"],
                )
            )

        assert all(result is not None for result in results)
        with pool.connect() as conn:
            rows = conn.execute(
                "SELECT package_id, status FROM asset_review_standard_packages "
                "WHERE owner_user_id = ? ORDER BY package_id",
                (7,),
            ).fetchall()
        states = {row["package_id"]: row["status"] for row in rows}
        assert list(states.values()).count("active") == 1
        assert list(states.values()).count("archived") == 1
    finally:
        pool.close()



def test_imported_professional_rules_start_technically_pending(tmp_path: Path) -> None:
    pool, repo = _repo(tmp_path)
    try:
        package = repo.create_standard_package(
            package_id="pkg-rule-technical-state",
            owner_user_id=7,
            name="Rule technical state",
            source_filename="rules.xlsx",
            source_sha256="d" * 64,
            source_storage_key="technical/rules.xlsx",
            summary={},
            items=[
                {
                    "sheet_name": "02_数据字典",
                    "sheet_role": "dictionary",
                    "canonical_field_code": "FIELD_A",
                    "row_number": 2,
                    "item_key": "字段编码=FIELD_A",
                    "payload": {"标准字段编码（Field Code）": "FIELD_A"},
                },
                {
                    "sheet_name": "05_CEL审核规则",
                    "sheet_role": "cel_rule",
                    "row_number": 2,
                    "item_key": "规则ID=RULE-001",
                    "payload": {"规则ID": "RULE-001", "CEL表达式（技术侧填写）": "待确认"},
                },
                {
                    "sheet_name": "06_计算校验规则",
                    "sheet_role": "calculation_rule",
                    "row_number": 2,
                    "item_key": "计算规则ID=CALC-001",
                    "payload": {"计算规则ID": "CALC-001", "公式/代码（技术侧填写）": "待确认"},
                },
            ],
            created_by=7,
        )
        items = repo.list_standard_package_items(package["package_id"])
        states = {item["sheet_role"]: item["technical_state"] for item in items}
        assert states == {
            "dictionary": "not_applicable",
            "cel_rule": "pending",
            "calculation_rule": "pending",
        }
        refreshed = repo.get_standard_package(package["package_id"])
        assert refreshed["technical_pending_count"] == 2
        assert refreshed["technical_passed_count"] == 0
    finally:
        pool.close()



def test_execution_query_returns_only_active_technically_passed_rules(tmp_path: Path) -> None:
    pool, repo = _repo(tmp_path)
    try:
        package = repo.create_standard_package(
            package_id="pkg-executable-rules",
            owner_user_id=7,
            name="Executable rules",
            source_filename="rules.xlsx",
            source_sha256="e" * 64,
            source_storage_key="technical/executable.xlsx",
            summary={},
            items=[
                {
                    "sheet_name": "02_数据字典",
                    "sheet_role": "dictionary",
                    "canonical_field_code": "FIELD_A",
                    "row_number": 2,
                    "item_key": "字段编码=FIELD_A",
                    "payload": {"标准字段编码（Field Code）": "FIELD_A"},
                },
                {
                    "sheet_name": "05_CEL审核规则",
                    "sheet_role": "cel_rule",
                    "row_number": 2,
                    "item_key": "规则ID=RULE-001",
                    "payload": {"规则ID": "RULE-001"},
                },
                {
                    "sheet_name": "06_计算校验规则",
                    "sheet_role": "calculation_rule",
                    "row_number": 2,
                    "item_key": "计算规则ID=CALC-001",
                    "payload": {"计算规则ID": "CALC-001"},
                },
            ],
            created_by=7,
        )
        items = repo.list_standard_package_items(package["package_id"])
        repo.review_standard_items(
            package_id=package["package_id"],
            item_ids=[item["item_id"] for item in items],
            decision="confirmed",
            comment="专业确认",
            reviewed_by=7,
        )
        repo.activate_standard_package(package["package_id"], activated_by=7)
        assert repo.list_executable_standard_rules(package["package_id"]) == []

        with pool.connect() as conn:
            conn.execute(
                "UPDATE asset_review_standard_items SET technical_state = 'passed' "
                "WHERE package_id = ? AND sheet_role = 'cel_rule'",
                (package["package_id"],),
            )
            conn.execute(
                "UPDATE asset_review_standard_items SET technical_state = 'failed' "
                "WHERE package_id = ? AND sheet_role = 'calculation_rule'",
                (package["package_id"],),
            )
        executable = repo.list_executable_standard_rules(package["package_id"])
        assert len(executable) == 1
        assert executable[0]["sheet_role"] == "cel_rule"
        assert executable[0]["technical_state"] == "passed"
    finally:
        pool.close()
