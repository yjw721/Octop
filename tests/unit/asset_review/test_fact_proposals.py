"""Persistence and lifecycle tests for document-derived fact proposals."""

from __future__ import annotations

import sqlite3
from hashlib import sha256
from types import SimpleNamespace

import pytest

from octop.api.routers.asset_review import (
    FactProposalGenerate,
    propose_document_facts,
)
from octop.infra.asset_review.storage import write_extracted, write_source
from octop.infra.users.identity import User
from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo


def _proposal_context(tmp_path, monkeypatch, *, source_file_type=""):
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_STORAGE_DIR", str(tmp_path / "private"))
    pool = SqlitePool(tmp_path / "fact-proposals.sqlite3")
    run_migrations(pool)
    user_id = UserRepo(pool).create(
        username="fact-proposal-owner",
        password_hash="hash",
        role="user",
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=user_id,
        name="Fact proposal project",
        project_type="enterprise_value",
    )
    package_id = "pkg-fact-proposals"
    package = repo.create_standard_package(
        package_id=package_id,
        owner_user_id=user_id,
        name="Fact proposal standard",
        source_filename="standard.xlsx",
        source_sha256="a" * 64,
        source_storage_key="standard/pkg-fact-proposals.xlsx",
        summary={
            "role_coverage": {
                "dictionary": {"present": True, "item_count": 1},
                "field_mapping": {"present": True, "item_count": 1},
            },
            "technical_rule_count": 0,
            "technical_rule_pending_count": 0,
            "warning_count": 0,
            "error_count": 0,
            "blocking_error_count": 0,
        },
        items=[
            {
                "sheet_name": "02_数据字典",
                "sheet_role": "dictionary",
                "canonical_field_code": "VALUATION_DATE",
                "row_number": 2,
                "item_key": "字段编码=VALUATION_DATE",
                "payload": {
                    "标准字段编码（Field Code）": "VALUATION_DATE",
                    "标准字段名称": "评估基准日",
                    "字段别名": "基准日;评估时点",
                },
            },
            {
                "sheet_name": "03_字段映射",
                "sheet_role": "field_mapping",
                "canonical_field_code": "VALUATION_DATE",
                "row_number": 2,
                "item_key": "字段映射编码=MAP-VAL-DATE",
                "payload": {
                    "字段映射编码（Mapping Code）": "MAP-VAL-DATE",
                    "源文件类型": source_file_type,
                    "目标标准字段编码（Field Code）": "VALUATION_DATE",
                    "源字段名称/表头": "评估基准日",
                    "别名/同义词": "评估时点",
                    "提取方式": "文本标签匹配",
                    "数据类型转换": "日期转ISO8601",
                    "单位/币种转换": "",
                    "标准化/清洗规则": "空白不得自动转为0",
                    "多来源冲突处理/来源优先级": "优先级=90",
                    "是否必需": "是",
                    "适用条件": "企业价值评估",
                    "样本文件ID": "SAMPLE-01",
                },
            }
        ],
        created_by=user_id,
    )
    items = repo.list_standard_package_items(package_id)
    repo.review_standard_items(
        package_id=package_id,
        item_ids=[item["item_id"] for item in items],
        decision="confirmed",
        comment="机构确认",
        reviewed_by=user_id,
    )
    repo.activate_standard_package(package_id, activated_by=user_id)
    binding = repo.bind_project_standard_package(
        str(project["project_id"]), package_id, bound_by=user_id
    )
    document_id = "01ARZ3NDEKTSV4RRFFQ69G5FAY"
    raw = b"Evaluation source"
    write_source(document_id, raw)
    extracted_key = write_extracted(
        document_id,
        [{
            "text": "评估基准日：2026-06-30",
            "locator": {"line": 1},
            "block_type": "text",
        }],
    )
    repo.create_document(
        project_id=str(project["project_id"]),
        filename="source.txt",
        media_type="text/plain",
        byte_size=len(raw),
        sha256=sha256(raw).hexdigest(),
        storage_key=f"{document_id}/source.bin",
        created_by=user_id,
        document_id=document_id,
    )
    repo.update_document_parse(
        document_id=document_id,
        status="parsed",
        block_count=1,
        extracted_key=extracted_key,
    )
    return pool, repo, user_id, str(project["project_id"]), document_id, binding


def _create_proposal(
    repo,
    user_id,
    project_id,
    document_id,
    binding,
    *,
    currency="",
    consolidation_scope="",
    source_priority=0,
    scope_metadata=None,
):
    return repo.create_fact_proposal(
        project_id=project_id,
        source_document_id=document_id,
        standard_binding_id=binding["binding_id"],
        proposal_fingerprint="b" * 64,
        field_code="VALUATION_DATE",
        candidate_value="2026-06-30",
        subject_key="",
        period_key="",
        unit="",
        matched_alias="评估基准日",
        confidence=0.9,
        source_locator={"line": 1},
        source_text="评估基准日：2026-06-30",
        created_by=user_id,
        currency=currency,
        consolidation_scope=consolidation_scope,
        source_priority=source_priority,
        scope_metadata=scope_metadata or {},
    )


def test_fact_proposal_is_idempotent_and_confirmation_creates_confirmed_fact(
    tmp_path, monkeypatch
):
    pool, repo, user_id, project_id, document_id, binding = _proposal_context(
        tmp_path, monkeypatch
    )
    try:
        first = _create_proposal(
            repo,
            user_id,
            project_id,
            document_id,
            binding,
            currency="CNY",
            consolidation_scope="合并口径",
            source_priority=80,
            scope_metadata={"reporting_entity": "母公司及子公司"},
        )
        repeated = _create_proposal(
            repo,
            user_id,
            project_id,
            document_id,
            binding,
            currency="CNY",
            consolidation_scope="合并口径",
            source_priority=80,
            scope_metadata={"reporting_entity": "母公司及子公司"},
        )
        assert first["proposal_id"] == repeated["proposal_id"]
        assert first["status"] == "pending"

        reviewed = repo.review_fact_proposal(
            first["proposal_id"],
            decision="confirmed",
            comment="核对原始资料后确认",
            reviewed_by=user_id,
        )
        assert reviewed is not None
        assert reviewed["status"] == "confirmed"
        fact = repo.get_fact_version(reviewed["fact_version_id"])
        assert fact is not None
        assert fact["status"] == "confirmed"
        assert fact["value"] == "2026-06-30"
        assert fact["currency"] == "CNY"
        assert fact["consolidation_scope"] == "合并口径"
        assert fact["source_priority"] == 80
        assert fact["scope_metadata"] == {"reporting_entity": "母公司及子公司"}
        events = repo.list_fact_proposal_events(first["proposal_id"])
        assert [event["event_type"] for event in reversed(events)] == [
            "created",
            "confirmed",
        ]
    finally:
        pool.close()


def test_rejected_fact_proposal_never_creates_a_fact(tmp_path, monkeypatch):
    pool, repo, user_id, project_id, document_id, binding = _proposal_context(
        tmp_path, monkeypatch
    )
    try:
        proposal = _create_proposal(repo, user_id, project_id, document_id, binding)
        reviewed = repo.review_fact_proposal(
            proposal["proposal_id"],
            decision="rejected",
            comment="字段匹配不正确",
            reviewed_by=user_id,
        )
        assert reviewed is not None
        assert reviewed["status"] == "rejected"
        assert reviewed["fact_version_id"] is None
        assert repo.list_current_facts(project_id) == []
    finally:
        pool.close()


def test_fact_proposal_revision_is_immutable_and_confirmation_uses_latest_value(
    tmp_path, monkeypatch
):
    pool, repo, user_id, project_id, document_id, binding = _proposal_context(
        tmp_path, monkeypatch
    )
    try:
        proposal = _create_proposal(repo, user_id, project_id, document_id, binding)
        revised = repo.revise_fact_proposal(
            proposal["proposal_id"],
            candidate_value="2026-07-01",
            subject_key="SUBSIDIARY_A",
            period_key="FY2026",
            unit="",
            currency="CNY",
            consolidation_scope="合并口径",
            source_priority=90,
            scope_metadata={"source_note": "按专业人员复核修订"},
            rationale="原候选日期与证据段落的最终日期不一致，复核后修订",
            actor_user_id=user_id,
        )
        assert revised is not None
        assert revised["revision_number"] == 1
        assert revised["candidate_value"] == "2026-07-01"
        assert revised["subject_key"] == "SUBSIDIARY_A"
        history = repo.list_fact_proposal_revisions(proposal["proposal_id"])
        assert len(history) == 1
        assert history[0]["rationale"].startswith("原候选日期")

        confirmed = repo.review_fact_proposal(
            proposal["proposal_id"],
            decision="confirmed",
            comment="复核修订值后确认",
            reviewed_by=user_id,
        )
        assert confirmed is not None
        fact = repo.get_fact_version(confirmed["fact_version_id"])
        assert fact is not None
        assert fact["value"] == "2026-07-01"
        assert fact["subject_key"] == "SUBSIDIARY_A"
        assert fact["period_key"] == "FY2026"
        assert fact["currency"] == "CNY"
        assert fact["consolidation_scope"] == "合并口径"
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_document_proposal_api_uses_confirmed_dictionary_and_persists_scope(
    tmp_path, monkeypatch
):
    pool, repo, user_id, project_id, document_id, binding = _proposal_context(
        tmp_path, monkeypatch
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    user = User(
        id=user_id,
        username="fact-proposal-api-owner",
        role="user",
        display_name=None,
    )
    try:
        result = await propose_document_facts(
            project_id,
            document_id,
            body=FactProposalGenerate(
                subject_key="ENTITY_A",
                period_key="FY2026",
                currency="CNY",
                consolidation_scope="合并口径",
                source_priority=0,
            ),
            server=server,
            user=user,
        )
        assert result["dictionary_count"] == 1
        assert result["proposal_count"] == 1
        assert (
            result["scope_suggestions"]["valuation_date_candidates"][0]["value"]
            == "2026-06-30"
        )
        assert result["scope_suggestions"]["requires_professional_confirmation"] is True
        assert result["unmatched_required_mappings"] == []
        proposal = result["items"][0]
        assert proposal["field_code"] == "VALUATION_DATE"
        assert proposal["candidate_value"] == "2026-06-30"
        assert proposal["status"] == "pending"
        assert proposal["source_locator"] == {"line": 1}
        assert proposal["subject_key"] == "ENTITY_A"
        assert proposal["period_key"] == "FY2026"
        assert proposal["currency"] == "CNY"
        assert proposal["consolidation_scope"] == "合并口径"
        mapping = proposal["scope_metadata"]["institution_mapping"]
        assert mapping["mapping_code"] == "MAP-VAL-DATE"
        assert mapping["data_type_conversion"] == "日期转ISO8601"
        assert proposal["scope_metadata"]["normalization"]["applied"] is True
        assert proposal["source_priority"] == 90
        persisted = repo.list_fact_proposals(project_id, status="pending")
        assert len(persisted) == 1
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_rejected_proposal_does_not_satisfy_required_mapping(
    tmp_path, monkeypatch
):
    pool, repo, user_id, project_id, document_id, _binding = _proposal_context(
        tmp_path, monkeypatch
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    user = User(
        id=user_id,
        username="fact-proposal-owner",
        role="user",
        display_name=None,
    )
    try:
        first = await propose_document_facts(
            project_id,
            document_id,
            body=FactProposalGenerate(),
            server=server,
            user=user,
        )
        assert first["proposal_count"] == 1
        rejected = repo.review_fact_proposal(
            first["items"][0]["proposal_id"],
            decision="rejected",
            comment="来源内容与必需映射不符",
            reviewed_by=user_id,
        )
        assert rejected is not None
        assert rejected["status"] == "rejected"

        repeated = await propose_document_facts(
            project_id,
            document_id,
            body=FactProposalGenerate(),
            server=server,
            user=user,
        )
        assert repeated["items"][0]["proposal_id"] == rejected["proposal_id"]
        assert repeated["items"][0]["status"] == "rejected"
        assert len(repeated["unmatched_required_mappings"]) == 1
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_required_mapping_source_type_mismatch_is_reported_and_not_applied(
    tmp_path, monkeypatch
):
    pool, repo, user_id, project_id, document_id, _binding = _proposal_context(
        tmp_path, monkeypatch, source_file_type="Excel"
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    user = User(
        id=user_id,
        username="fact-proposal-owner",
        role="user",
        display_name=None,
    )
    try:
        result = await propose_document_facts(
            project_id,
            document_id,
            body=FactProposalGenerate(),
            server=server,
            user=user,
        )
        assert result["proposal_count"] == 1
        assert len(result["unmatched_required_mappings"]) == 1
        assert result["unmatched_required_mappings"][0]["source_type_match"] is False
        proposal = result["items"][0]
        assert "institution_mapping" not in proposal["scope_metadata"]
        assert proposal["status"] == "pending"
    finally:
        pool.close()


def test_document_parse_claim_is_atomic_and_failed_parses_are_retryable(
    tmp_path, monkeypatch
) -> None:
    _, repo, _, _, document_id, _ = _proposal_context(tmp_path, monkeypatch)

    assert repo.claim_document_parse(document_id) == {"state": "parsed"}
    with pytest.raises(sqlite3.IntegrityError):
        with repo._db.transaction() as conn:
            conn.execute(
                "UPDATE asset_review_documents SET parse_status = 'parsing' "
                "WHERE document_id = ?",
                (document_id,),
            )
    first_claim = repo.claim_document_parse(document_id, retry_parsed=True)
    assert first_claim is not None
    assert first_claim["state"] == "claimed"
    assert repo.claim_document_parse(document_id) == {"state": "parsing"}

    repo.update_document_parse(
        document_id=document_id,
        status="failed",
        error="temporary parser failure",
        claim_token=first_claim["token"],
    )
    retry_claim = repo.claim_document_parse(document_id)
    assert retry_claim is not None
    assert retry_claim["state"] == "claimed"
    assert repo.claim_document_parse(document_id) == {"state": "parsing"}

    repo.update_document_parse(
        document_id=document_id,
        status="parsed",
        block_count=1,
        extracted_key=f"{document_id}/extracted.json",
        claim_token=retry_claim["token"],
    )
    assert repo.claim_document_parse(document_id) == {"state": "parsed"}


def test_document_parse_claim_rejects_unknown_document_and_invalid_lease(
    tmp_path, monkeypatch
) -> None:
    _, repo, _, _, _, _ = _proposal_context(tmp_path, monkeypatch)

    assert repo.claim_document_parse("missing-document") is None
    with pytest.raises(ValueError, match="lease must be between"):
        repo.claim_document_parse(
            "01ARZ3NDEKTSV4RRFFQ69G5FAY",
            lease_seconds=10,
        )


def test_expired_parse_claim_is_fenced_from_overwriting_a_new_attempt(
    tmp_path, monkeypatch
) -> None:
    _, repo, _, _, document_id, _ = _proposal_context(tmp_path, monkeypatch)
    with repo._db.transaction() as conn:
        conn.execute(
            "UPDATE asset_review_documents SET parse_claim_token = ?, "
            "parse_claimed_at = ? WHERE document_id = ?",
            ("expired-claim", 1, document_id),
        )

    current_claim = repo.claim_document_parse(document_id, retry_parsed=True)
    assert current_claim is not None
    assert current_claim["state"] == "claimed"
    assert current_claim["token"] != "expired-claim"

    stale_update = repo.update_document_parse(
        document_id=document_id,
        status="failed",
        error="late result from expired worker",
        claim_token="expired-claim",
    )
    assert stale_update is False
    assert repo.get_document(document_id)["parse_status"] == "parsed"

    current_update = repo.update_document_parse(
        document_id=document_id,
        status="parsed",
        block_count=1,
        extracted_key=f"{document_id}/extracted.json",
        claim_token=current_claim["token"],
    )
    assert current_update is True
    assert repo.get_document(document_id)["parse_claim_token"] is None


def test_document_cannot_be_deleted_while_parse_claim_is_active(
    tmp_path, monkeypatch
) -> None:
    _, repo, _, _, document_id, _ = _proposal_context(tmp_path, monkeypatch)
    claim = repo.claim_document_parse(document_id, retry_parsed=True)
    assert claim is not None and claim["state"] == "claimed"

    with pytest.raises(ValueError, match="currently in progress"):
        repo.delete_document(document_id)

    repo.update_document_parse(
        document_id=document_id,
        status="failed",
        error="cancelled",
        claim_token=claim["token"],
    )
    deleted = repo.delete_document(document_id)
    assert deleted is not None
