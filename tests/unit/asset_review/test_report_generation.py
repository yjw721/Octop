from octop.infra.asset_review.report_generation import (
    build_chapter_context,
    resolve_template_values,
)


def test_template_values_require_unique_confirmed_fact_match() -> None:
    variables = [
        {"variable_name": "revenue", "mapping_status": "mapped", "field_code": "REV"},
        {"variable_name": "note", "mapping_status": "ignored"},
    ]
    facts = [
        {
            "field_code": "REV",
            "value": 100,
            "status": "confirmed",
            "subject_key": "A",
            "period_key": "2025",
        },
        {
            "field_code": "REV",
            "value": 200,
            "status": "confirmed",
            "subject_key": "B",
            "period_key": "2025",
        },
        {
            "field_code": "REV",
            "value": 300,
            "status": "pending",
            "subject_key": "A",
            "period_key": "2025",
        },
    ]
    mapping, values, ambiguous = resolve_template_values(variables, facts)
    assert "revenue" not in mapping
    assert values["__ASSET_REVIEW_IGNORED__"] == ""
    assert ambiguous[0]["field_code"] == "REV"
    mapping, values, ambiguous = resolve_template_values(
        variables, facts, subject_key="A", period_key="2025"
    )
    assert mapping == {"revenue": "REV", "note": "__ASSET_REVIEW_IGNORED__"}
    assert values["REV"] == 100
    assert ambiguous == []


def test_chapter_config_is_scoped_to_exact_template_and_business_type() -> None:
    template = {
        "template_code": "GOODWILL-01",
        "business_type": "goodwill_impairment",
        "structure": {"headings": [{"text": "Fallback heading"}]},
    }
    items = [
        {
            "review_state": "confirmed",
            "payload": {
                "模板ID": "GOODWILL-01",
                "业务类型": "goodwill_impairment",
                "章节编码": "C1",
                "章节名称": "基本事项",
                "所需统一字段编码": "VALUATION_DATE，REPORT_DATE",
                "生成方式": "template",
            },
        },
        {
            "review_state": "confirmed",
            "payload": {
                "模板ID": "TPL-EV-01",
                "业务类型": "enterprise_value",
                "章节名称": "企业价值章节",
            },
        },
    ]
    sections = build_chapter_context(
        template=template,
        standard_items=items,
        facts=[{"field_code": "VALUATION_DATE", "status": "confirmed"}],
    )
    assert len(sections) == 1
    assert sections[0]["section_name"] == "基本事项"
    assert sections[0]["available_field_codes"] == ["VALUATION_DATE"]
    assert sections[0]["missing_field_codes"] == ["REPORT_DATE"]

def test_chapter_context_rejects_duplicate_section_codes() -> None:
    template = {
        "template_code": "GOODWILL-01",
        "business_type": "goodwill_impairment",
        "structure": {},
    }
    items = [
        {
            "review_state": "confirmed",
            "payload": {
                "模板ID": "GOODWILL-01",
                "业务类型": "goodwill_impairment",
                "章节编码": "C1",
                "章节名称": "基本事项",
            },
        },
        {
            "review_state": "confirmed",
            "payload": {
                "模板ID": "GOODWILL-01",
                "业务类型": "goodwill_impairment",
                "章节编码": "c1",
                "章节名称": "评估结论",
            },
        },
    ]

    import pytest

    with pytest.raises(ValueError, match="章节编码重复"):
        build_chapter_context(template=template, standard_items=items, facts=[])

