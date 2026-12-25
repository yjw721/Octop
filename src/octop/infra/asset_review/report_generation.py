"""Conservative report draft assembly from published templates and confirmed facts."""
from __future__ import annotations
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

def _split_codes(value: Any) -> list[str]:
    if value is None: return []
    if isinstance(value, (list, tuple)): return [str(x).strip() for x in value if str(x).strip()]
    return [x.strip() for x in re.split(r"[,，;；、\n]+", str(value)) if x.strip()]

def _column(payload: Mapping[str, Any], *names: str) -> Any:
    normalized = {re.sub(r"\s+", "", str(k)).casefold(): v for k, v in payload.items()}
    for name in names:
        key = re.sub(r"\s+", "", name).casefold()
        if key in normalized: return normalized[key]
    return None

def build_chapter_context(*, template: Mapping[str, Any], standard_items: Sequence[Mapping[str, Any]], facts: Sequence[Mapping[str, Any]], subject_key: str | None = None, period_key: str | None = None) -> list[dict[str, Any]]:
    configured: list[dict[str, Any]] = []
    template_code, business_type = str(template.get("template_code") or ""), str(template.get("business_type") or "")
    for item in standard_items:
        if item.get("review_state") != "confirmed": continue
        payload = item.get("payload") or {}
        if not isinstance(payload, Mapping): continue
        if str(_column(payload, "模板ID", "模板编码", "template_id", "template_code") or "").strip() != template_code: continue
        if str(_column(payload, "业务类型", "business_type") or "").strip() != business_type: continue
        name = _column(payload, "章节名称", "chapter_name")
        if not name: continue
        configured.append({"chapter_code": str(_column(payload, "章节编码", "chapter_code") or f"CH-{len(configured)+1:03d}"), "chapter_name": str(name), "generation_mode": str(_column(payload, "生成方式", "generation_mode") or "manual"), "field_codes": _split_codes(_column(payload, "所需统一字段编码", "字段编码", "field_codes", "required_field_codes"))})
    if not configured:
        for i, heading in enumerate((template.get("structure") or {}).get("headings") or [], 1):
            if isinstance(heading, Mapping) and str(heading.get("text") or "").strip():
                configured.append({"chapter_code": f"HEADING-{i:03d}", "chapter_name": str(heading["text"]).strip(), "generation_mode": "manual", "field_codes": []})
    usable = [f for f in facts if f.get("status") == "confirmed" and (subject_key is None or str(f.get("subject_key") or "") == subject_key) and (period_key is None or str(f.get("period_key") or "") == period_key)]
    available = {str(f.get("field_code")) for f in usable if f.get("field_code")}
    return [{"section_code": ch["chapter_code"], "section_name": ch["chapter_name"], "ordinal": i, "generation_mode": ch["generation_mode"], "required_field_codes": ch["field_codes"], "available_field_codes": [c for c in ch["field_codes"] if c in available], "missing_field_codes": [c for c in ch["field_codes"] if c not in available], "content": "", "status": "pending_content"} for i, ch in enumerate(configured, 1)]

def resolve_template_values(variables: Sequence[Mapping[str, Any]], facts: Sequence[Mapping[str, Any]], *, subject_key: str | None = None, period_key: str | None = None) -> tuple[dict[str, str], dict[str, Any], list[dict[str, Any]]]:
    grouped: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for fact in facts:
        if fact.get("status") != "confirmed": continue
        if subject_key is not None and str(fact.get("subject_key") or "") != subject_key: continue
        if period_key is not None and str(fact.get("period_key") or "") != period_key: continue
        code = str(fact.get("field_code") or "")
        if code: grouped[code].append(fact)
    mapping: dict[str, str] = {}
    values: dict[str, Any] = {}
    ambiguous: list[dict[str, Any]] = []
    for var in variables:
        name, state = str(var.get("variable_name") or ""), var.get("mapping_status")
        if state == "ignored":
            mapping[name] = "__ASSET_REVIEW_IGNORED__"
            values["__ASSET_REVIEW_IGNORED__"] = ""
        elif state == "mapped":
            code = str(var.get("field_code") or "")
            candidates = grouped.get(code, [])
            if len(candidates) == 1: mapping[name], values[code] = code, candidates[0].get("value")
            elif len(candidates) > 1:
                ambiguous.append({"variable_name": name, "field_code": code, "candidate_count": len(candidates), "subject_keys": sorted({str(x.get("subject_key") or "") for x in candidates}), "period_keys": sorted({str(x.get("period_key") or "") for x in candidates})})
    return mapping, values, ambiguous

def build_generation_summary(*, variables: Sequence[Mapping[str, Any]], unresolved_variables: Sequence[str], ambiguous_fields: Sequence[Mapping[str, Any]], sections: Sequence[Mapping[str, Any]], confirmed_fact_count: int, excluded_unconfirmed_count: int) -> dict[str, Any]:
    return {"variable_count": len(variables), "resolved_variable_count": len(variables)-len(unresolved_variables), "unresolved_variables": list(unresolved_variables), "ambiguous_fields": list(ambiguous_fields), "section_count": len(sections), "sections_pending_content": sum(1 for x in sections if x.get("status") == "pending_content"), "confirmed_fact_count": confirmed_fact_count, "excluded_unconfirmed_fact_count": excluded_unconfirmed_count, "professional_narrative_generated": False, "report_state": "draft"}
