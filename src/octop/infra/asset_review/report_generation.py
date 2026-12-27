"""Conservative report draft assembly from published templates and confirmed facts."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any


def _split_codes(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [part.strip() for part in re.split(r"[,，;；、\n]+", str(value)) if part.strip()]


def _column(payload: Mapping[str, Any], *names: str) -> Any:
    normalized = {re.sub(r"\s+", "", str(key)).casefold(): value for key, value in payload.items()}
    for name in names:
        key = re.sub(r"\s+", "", name).casefold()
        if key in normalized:
            return normalized[key]
    return None


def build_chapter_context(
    *,
    template: Mapping[str, Any],
    standard_items: Sequence[Mapping[str, Any]],
    facts: Sequence[Mapping[str, Any]],
    subject_key: str | None = None,
    period_key: str | None = None,
    currency: str = "",
    consolidation_scope: str = "",
) -> list[dict[str, Any]]:
    """Use only confirmed chapter rows matching both template code and business type."""
    configured: list[dict[str, Any]] = []
    template_code = str(template.get("template_code") or "")
    business_type = str(template.get("business_type") or "")
    for item in standard_items:
        if item.get("review_state") != "confirmed":
            continue
        payload = item.get("payload") or {}
        if not isinstance(payload, Mapping):
            continue
        mapped_template = _column(payload, "模板ID", "模板编码", "template_id", "template_code")
        mapped_business = _column(payload, "业务类型", "business_type")
        if str(mapped_template or "").strip() != template_code:
            continue
        if str(mapped_business or "").strip() != business_type:
            continue
        chapter_name = _column(payload, "章节名称", "chapter_name")
        if not chapter_name:
            continue
        chapter_code = str(_column(payload, "章节编码", "chapter_code") or "").strip()
        configured.append(
            {
                "chapter_code": chapter_code or f"CH-{len(configured) + 1:03d}",
                "chapter_name": str(chapter_name).strip(),
                "generation_mode": str(_column(payload, "生成方式", "generation_mode") or "manual"),
                "field_codes": _split_codes(
                    _column(
                        payload,
                        "所需统一字段编码",
                        "字段编码",
                        "field_codes",
                        "required_field_codes",
                    )
                ),
            }
        )

    seen_chapter_codes: set[str] = set()
    for chapter in configured:
        normalized_code = str(chapter["chapter_code"]).casefold()
        if normalized_code in seen_chapter_codes:
            raise ValueError(f"报告章节编码重复：{chapter['chapter_code']}")
        seen_chapter_codes.add(normalized_code)

    if not configured:
        headings = (template.get("structure") or {}).get("headings") or []
        for index, heading in enumerate(headings, 1):
            if isinstance(heading, Mapping) and str(heading.get("text") or "").strip():
                configured.append(
                    {
                        "chapter_code": f"HEADING-{index:03d}",
                        "chapter_name": str(heading["text"]).strip(),
                        "generation_mode": "manual",
                        "field_codes": [],
                    }
                )

    usable = [
        fact
        for fact in facts
        if fact.get("status") == "confirmed"
        and (subject_key is None or str(fact.get("subject_key") or "") == subject_key)
        and (period_key is None or str(fact.get("period_key") or "") == period_key)
        and (not currency or str(fact.get("currency") or "").upper() == currency.upper())
        and (
            not consolidation_scope
            or str(fact.get("consolidation_scope") or "") == consolidation_scope
        )
    ]
    field_counts: dict[str, int] = defaultdict(int)
    for fact in usable:
        code = str(fact.get("field_code") or "")
        if code:
            field_counts[code] += 1
    return [
        {
            "section_code": chapter["chapter_code"],
            "section_name": chapter["chapter_name"],
            "ordinal": index,
            "generation_mode": chapter["generation_mode"],
            "required_field_codes": chapter["field_codes"],
            "available_field_codes": [
                code for code in chapter["field_codes"] if field_counts.get(code) == 1
            ],
            "ambiguous_field_codes": [
                code for code in chapter["field_codes"] if field_counts.get(code, 0) > 1
            ],
            "missing_field_codes": [
                code for code in chapter["field_codes"] if field_counts.get(code, 0) == 0
            ],
            "content": "",
            "status": "pending_content",
        }
        for index, chapter in enumerate(configured, 1)
    ]


def resolve_template_values(
    variables: Sequence[Mapping[str, Any]],
    facts: Sequence[Mapping[str, Any]],
    *,
    subject_key: str | None = None,
    period_key: str | None = None,
    currency: str = "",
    consolidation_scope: str = "",
) -> tuple[dict[str, str], dict[str, Any], list[dict[str, Any]]]:
    """Resolve a mapped variable only when exactly one confirmed fact matches."""
    grouped: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for fact in facts:
        if fact.get("status") != "confirmed":
            continue
        if subject_key is not None and str(fact.get("subject_key") or "") != subject_key:
            continue
        if period_key is not None and str(fact.get("period_key") or "") != period_key:
            continue
        if currency and str(fact.get("currency") or "").upper() != currency.upper():
            continue
        if consolidation_scope and str(fact.get("consolidation_scope") or "") != consolidation_scope:
            continue
        code = str(fact.get("field_code") or "")
        if code:
            grouped[code].append(fact)

    mapping: dict[str, str] = {}
    values: dict[str, Any] = {}
    ambiguous: list[dict[str, Any]] = []
    for variable in variables:
        name = str(variable.get("variable_name") or "")
        state = variable.get("mapping_status")
        if state == "ignored":
            mapping[name] = "__ASSET_REVIEW_IGNORED__"
            values["__ASSET_REVIEW_IGNORED__"] = ""
        elif state == "mapped":
            code = str(variable.get("field_code") or "")
            candidates = grouped.get(code, [])
            if len(candidates) == 1:
                mapping[name] = code
                values[code] = candidates[0].get("value")
            elif len(candidates) > 1:
                ambiguous.append(
                    {
                        "variable_name": name,
                        "field_code": code,
                        "candidate_count": len(candidates),
                        "subject_keys": sorted(
                            {str(item.get("subject_key") or "") for item in candidates}
                        ),
                        "period_keys": sorted(
                            {str(item.get("period_key") or "") for item in candidates}
                        ),
                        "currencies": sorted(
                            {str(item.get("currency") or "") for item in candidates}
                        ),
                        "consolidation_scopes": sorted(
                            {
                                str(item.get("consolidation_scope") or "")
                                for item in candidates
                            }
                        ),
                        "units": sorted(
                            {str(item.get("unit") or "") for item in candidates}
                        ),
                    }
                )
    return mapping, values, ambiguous


def build_generation_summary(
    *,
    variables: Sequence[Mapping[str, Any]],
    unresolved_variables: Sequence[str],
    ambiguous_fields: Sequence[Mapping[str, Any]],
    sections: Sequence[Mapping[str, Any]],
    confirmed_fact_count: int,
    excluded_unconfirmed_count: int,
) -> dict[str, Any]:
    return {
        "variable_count": len(variables),
        "resolved_variable_count": len(variables) - len(unresolved_variables),
        "unresolved_variables": list(unresolved_variables),
        "ambiguous_fields": list(ambiguous_fields),
        "section_count": len(sections),
        "sections_pending_content": sum(
            1 for item in sections if item.get("status") == "pending_content"
        ),
        "confirmed_fact_count": confirmed_fact_count,
        "excluded_unconfirmed_fact_count": excluded_unconfirmed_count,
        "professional_narrative_generated": False,
        "report_state": "draft",
    }
