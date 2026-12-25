from octop.infra.asset_review.chapter_writer import (
    build_chapter_prompt,
    parse_chapter_response,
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
    assert result["citations"] == [
        {"fact_version_id": "FACT-V1", "field_code": "SUBJECT_NAME"}
    ]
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
