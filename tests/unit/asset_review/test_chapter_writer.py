from octop.infra.asset_review.chapter_writer import (
    build_chapter_prompt,
    build_citation_trace,
    build_evidence_manifest,
    parse_chapter_response,
    resolve_prompt_profile,
)


def test_chapter_prompt_contains_confirmed_evidence_and_institution_guidance() -> None:
    prompt = build_chapter_prompt(
        report={"template_code": "GW-01", "subject_key": "CGU-A"},
        section={
            "section_code": "C1",
            "section_name": "评估对象",
            "required_field_codes": ["SUBJECT_NAME"],
            "missing_field_codes": [],
        },
        facts=[
            {
                "fact_version_id": "FACT-V1",
                "field_code": "SUBJECT_NAME",
                "value": "测试资产组",
                "source_locator": {"sheet": "基本信息", "row": 2},
            }
        ],
        guidance={"写作指引": "描述评估对象，不得添加未经确认信息"},
    )
    assert "FACT-V1" in prompt["user"]
    assert "测试资产组" in prompt["user"]
    assert "不得添加未经确认信息" in prompt["user"]


def test_chapter_response_discards_unrecognized_fact_citations() -> None:
    result = parse_chapter_response(
        '{"content_markdown":"评估对象为测试资产组。","citations":['
        '{"fact_version_id":"FACT-V1","field_code":"SUBJECT_NAME"},'
        '{"fact_version_id":"MADE-UP","field_code":"FAKE"}],'
        '"missing_data":["尚缺少权属资料"],"warnings":[]}',
        allowed_fact_ids={"FACT-V1"},
    )
    assert result["content_markdown"] == "评估对象为测试资产组。"
    assert result["citations"] == [{"fact_version_id": "FACT-V1", "field_code": "SUBJECT_NAME"}]
    assert result["missing_data"] == ["尚缺少权属资料"]
    assert any("无法验证" in warning for warning in result["warnings"])


def test_non_json_model_output_is_retained_as_unverified_draft() -> None:
    result = parse_chapter_response("这是一段模型输出。", allowed_fact_ids=set())
    assert result["content_markdown"] == "这是一段模型输出。"
    assert result["citations"] == []
    assert result["warnings"]


def test_chapter_response_rejects_field_code_mismatch_and_duplicate_citations() -> None:
    result = parse_chapter_response(
        '{"content_markdown":"测试正文","citations":['
        '{"fact_version_id":"FACT-V1","field_code":"WRONG_FIELD"},'
        '{"fact_version_id":"FACT-V1","field_code":"SUBJECT_NAME"}],'
        '"missing_data":[],"warnings":[]}',
        allowed_fact_ids={"FACT-V1"},
        allowed_fact_fields={"FACT-V1": "SUBJECT_NAME"},
    )
    assert result["citations"] == [{"fact_version_id": "FACT-V1", "field_code": "SUBJECT_NAME"}]
    assert any("无法验证" in warning for warning in result["warnings"])


def test_chapter_response_keeps_only_unique_field_matched_citations() -> None:
    result = parse_chapter_response(
        '{"content_markdown":"测试正文","citations":['
        '{"fact_version_id":"FACT-V1","field_code":"SUBJECT_NAME"},'
        '{"fact_version_id":"FACT-V2","field_code":"VALUATION_DATE"}],'
        '"missing_data":[],"warnings":[]}',
        allowed_fact_ids={"FACT-V1", "FACT-V2"},
        allowed_fact_fields={"FACT-V1": "SUBJECT_NAME", "FACT-V2": "VALUATION_DATE"},
    )
    assert result["citations"] == [
        {"fact_version_id": "FACT-V1", "field_code": "SUBJECT_NAME"},
        {"fact_version_id": "FACT-V2", "field_code": "VALUATION_DATE"},
    ]


def test_chapter_response_ignores_non_string_metadata_entries() -> None:
    result = parse_chapter_response(
        '{"content_markdown":"测试正文","citations":[],"missing_data":[{}, "缺少权属资料"],'
        '"warnings":[null, "需要专业判断"]}',
        allowed_fact_ids=set(),
    )
    assert result["missing_data"] == ["缺少权属资料"]
    assert result["warnings"] == ["需要专业判断"]


def test_prompt_profile_is_resolved_from_confirmed_workbook_configuration() -> None:
    profile = resolve_prompt_profile(
        {
            "提示词配置编码": "GW-CHAPTER-01",
            "提示词配置版本": "3",
            "AI角色定位": "资产减值测试报告章节撰写助手",
            "专业写作规则": "严格区分预测数据与历史数据",
            "写作风格": "正式、审慎",
            "必须包含内容": "资产组识别\n预测期说明",
            "禁止生成内容": ["未经确认的折现率"],
            "章节质量检查项": ["数据期间一致", "金额单位一致"],
        }
    )
    assert profile["profile_code"] == "GW-CHAPTER-01"
    assert profile["resolved_version"] == "3"
    assert profile["required_elements"] == ["资产组识别", "预测期说明"]
    assert profile["forbidden_content"] == ["未经确认的折现率"]
    assert profile["quality_checks"] == ["数据期间一致", "金额单位一致"]


def test_nested_prompt_profile_json_is_supported() -> None:
    profile = resolve_prompt_profile(
        {
            "AI提示词配置": (
                '{"profile_code":"CUSTOM-01","profile_version":"1",'
                '"section_instructions":"按模板章节顺序撰写",'
                '"quality_checks":["引用可追溯"]}'
            )
        }
    )
    assert profile["profile_code"] == "CUSTOM-01"
    assert profile["section_instructions"] == "按模板章节顺序撰写"
    assert profile["quality_checks"] == ["引用可追溯"]


def test_chapter_prompt_uses_profile_without_replacing_mandatory_guardrails() -> None:
    prompt = build_chapter_prompt(
        report={
            "template_code": "GW-01",
            "template_version": "2",
            "business_type": "goodwill_impairment",
        },
        section={
            "section_code": "C1",
            "section_name": "资产组识别",
            "required_field_codes": ["CGU_NAME"],
        },
        facts=[{"fact_version_id": "F-1", "field_code": "CGU_NAME", "value": "测试资产组"}],
        guidance={
            "提示词配置编码": "GW-CGU",
            "提示词配置版本": "4",
            "章节写作要求": "说明资产组识别依据",
            "质量检查要求": "检查主体名称一致性",
        },
    )
    assert prompt["prompt_version"] == "asset-review-chapter-writer-v2:GW-CGU@4"
    assert "不得补造数据" in prompt["system"]
    assert "改变输出结构" in prompt["system"]
    assert "说明资产组识别依据" in prompt["user"]
    assert "检查主体名称一致性" in prompt["user"]
    assert "goodwill_impairment" in prompt["user"]


def test_evidence_manifest_preserves_values_sources_and_stable_hash() -> None:
    facts = [
        {
            "fact_version_id": "FACT-V2",
            "field_code": "VALUATION_DATE",
            "value": "2026-12-01",
            "unit": "",
            "subject_key": "SUBJECT-A",
            "period_key": "2026",
            "source_document_id": "DOC-2",
            "source_locator": {"page": 4, "paragraph": 2},
        },
        {
            "fact_version_id": "FACT-V1",
            "field_code": "SUBJECT_NAME",
            "value": "测试资产组",
            "source_document_id": "DOC-1",
            "source_locator": {"sheet": "基本信息", "row": 3},
        },
    ]
    manifest = build_evidence_manifest(facts)
    reordered = build_evidence_manifest(list(reversed(facts)))
    assert manifest["schema_version"] == 1
    assert manifest["fact_count"] == 2
    assert manifest["facts"][0]["fact_version_id"] == "FACT-V1"
    assert manifest["facts"][1]["source_locator"] == {"page": 4, "paragraph": 2}
    assert manifest["sha256"] == reordered["sha256"]
    assert manifest["facts"][0]["value"] == "测试资产组"


def test_evidence_manifest_deduplicates_fact_versions() -> None:
    fact = {"fact_version_id": "FACT-V1", "field_code": "SUBJECT_NAME", "value": "A"}
    manifest = build_evidence_manifest([fact, fact])
    assert manifest["fact_count"] == 1
    assert len(manifest["facts"]) == 1


def test_citation_trace_resolves_source_evidence_and_flags_missing_snapshot_rows() -> None:
    trace = build_citation_trace(
        {
            "draft_id": "DRAFT-1",
            "report_id": "REPORT-1",
            "section_code": "C1",
            "version": 2,
            "model_ref": "local/model-a",
            "prompt_version": "profile-a@2",
            "citations": [
                {"fact_version_id": "FACT-V1", "field_code": "SUBJECT_NAME"},
                {"fact_version_id": "FACT-MISSING", "field_code": "AMOUNT"},
            ],
            "input_snapshot": {
                "prompt_sha256": "prompt-hash",
                "prompt_profile_sha256": "profile-hash",
                "evidence_manifest": {
                    "sha256": "manifest-hash",
                    "fact_count": 1,
                    "facts": [
                        {
                            "fact_version_id": "FACT-V1",
                            "field_code": "SUBJECT_NAME",
                            "value": "测试资产组",
                            "source_document_id": "DOC-1",
                            "source_locator": {"page": 2},
                        }
                    ],
                },
            },
        }
    )
    assert trace["traceable_citation_count"] == 1
    assert trace["citations"][0]["evidence"]["value"] == "测试资产组"
    assert trace["citations"][0]["evidence"]["source_locator"] == {"page": 2}
    assert trace["unresolved_citations"] == [
        {"fact_version_id": "FACT-MISSING", "field_code": "AMOUNT"}
    ]
    assert trace["prompt_sha256"] == "prompt-hash"


def test_numeric_claim_validator_matches_cited_values_units_and_dates() -> None:
    from octop.infra.asset_review.chapter_writer import validate_numeric_claims

    facts = [
        {
            "fact_version_id": "FACT-REVENUE",
            "field_code": "REVENUE",
            "value": "1200.00",
            "unit": "万元",
        },
        {
            "fact_version_id": "FACT-DATE",
            "field_code": "VALUATION_DATE",
            "value": "2025-12-31",
            "unit": "",
        },
    ]
    citations = [
        {"fact_version_id": "FACT-REVENUE", "field_code": "REVENUE"},
        {"fact_version_id": "FACT-DATE", "field_code": "VALUATION_DATE"},
    ]
    warnings = validate_numeric_claims(
        "营业收入为1,200.00万元，评估基准日为2025年12月31日。",
        facts=facts,
        citations=citations,
    )
    assert warnings == []


def test_numeric_claim_validator_warns_for_uncited_or_mismatched_numbers() -> None:
    from octop.infra.asset_review.chapter_writer import validate_numeric_claims

    facts = [
        {
            "fact_version_id": "FACT-REVENUE",
            "field_code": "REVENUE",
            "value": "1200",
            "unit": "万元",
        }
    ]
    warnings = validate_numeric_claims(
        "营业收入为1300万元，评估基准日为2026-12-31。",
        facts=facts,
        citations=[{"fact_version_id": "FACT-REVENUE", "field_code": "REVENUE"}],
    )
    assert len(warnings) == 1
    assert "number:1300:万元" in warnings[0]
    assert "date:20261231" in warnings[0]

    uncited = validate_numeric_claims(
        "营业收入为1200万元。",
        facts=facts,
        citations=[],
    )
    assert uncited and "number:1200:万元" in uncited[0]
