"""Config-driven extraction, reconciliation and deterministic report assembly."""
from __future__ import annotations
import csv, io, json, re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

@dataclass(frozen=True)
class SourceBlock:
    text: str
    locator: dict[str, Any]
    block_type: str = "text"

@dataclass(frozen=True)
class ExtractionProposal:
    field_code: str
    value: str
    source_locator: dict[str, Any]
    matched_alias: str
    confidence: float = 0.65
    status: str = "pending"

def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030", "utf-16"):
        try: return data.decode(encoding)
        except UnicodeDecodeError: pass
    return data.decode("utf-8", errors="replace")

def extract_source_blocks(filename: str, content: bytes) -> list[SourceBlock]:
    suffix = Path(filename).suffix.lower()
    if suffix in {".txt", ".md", ".json", ".xml"}:
        return [SourceBlock(line, {"line": i}, "text") for i,line in enumerate(_decode(content).splitlines(),1) if line.strip()]
    if suffix == ".csv":
        return [SourceBlock(" | ".join(row), {"row":i}, "row") for i,row in enumerate(csv.reader(io.StringIO(_decode(content))),1) if any(c.strip() for c in row)]
    if suffix in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook
        wb=load_workbook(io.BytesIO(content),read_only=True,data_only=True); out=[]
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                vals=[str(c.value).strip() for c in row if c.value is not None]
                if vals: out.append(SourceBlock(" | ".join(vals),{"sheet":ws.title,"row":row[0].row,"cells":[c.coordinate for c in row if c.value is not None]},"row"))
        wb.close(); return out
    if suffix == ".docx":
        from docx import Document
        d=Document(io.BytesIO(content)); out=[]
        for i,p in enumerate(d.paragraphs,1):
            if p.text.strip(): out.append(SourceBlock(p.text,{"paragraph":i},"paragraph"))
        for ti,t in enumerate(d.tables,1):
            for ri,row in enumerate(t.rows,1):
                value=" | ".join(c.text.strip() for c in row.cells)
                if value.strip(" |"): out.append(SourceBlock(value,{"table":ti,"row":ri},"table_row"))
        return out
    if suffix == ".pdf":
        from pypdf import PdfReader
        reader=PdfReader(io.BytesIO(content)); out=[]
        for i,p in enumerate(reader.pages,1):
            value=p.extract_text() or ""
            if value.strip(): out.append(SourceBlock(value,{"page":i},"page"))
        return out
    raise ValueError(f"unsupported document type: {suffix or 'unknown'}")

def propose_field_matches(blocks: Sequence[SourceBlock], dictionary: Sequence[Mapping[str,Any]]) -> list[ExtractionProposal]:
    proposals=[]
    for field in dictionary:
        code=str(field.get("field_code") or field.get("字段编码") or "").strip()
        if not code: continue
        aliases=[field.get("field_name"),field.get("system_field_name"),field.get("display_name"),field.get("中文名称")]
        aliases.extend(field.get("aliases") or [])
        aliases=sorted({str(a).strip() for a in aliases if a and len(str(a).strip())>=2},key=len,reverse=True)
        for block in blocks:
            for alias in aliases:
                m=re.search(re.escape(alias)+r"\s*[:：=]\s*([^\n|；;]{1,240})",block.text,re.I)
                if m:
                    proposals.append(ExtractionProposal(code,m.group(1).strip(),dict(block.locator),alias)); break
    return proposals

def _canonical(value: Any) -> str:
    if value is None: return ""
    try: return str(Decimal(str(value).replace(",","").strip()).normalize())
    except (InvalidOperation,ValueError): return re.sub(r"\s+","",str(value)).casefold()

def detect_fact_conflicts(facts: Iterable[Mapping[str,Any]]) -> list[dict[str,Any]]:
    groups=defaultdict(list)
    for f in facts:
        if f.get("is_current",True):
            groups[(str(f.get("field_code") or ""),str(f.get("subject_key") or ""),str(f.get("period_key") or ""))].append(f)
    conflicts=[]
    for (field,subject,period),items in groups.items():
        values=defaultdict(list)
        for item in items:
            value=item.get("value")
            if value is None and item.get("value_json"):
                try: value=json.loads(item["value_json"])
                except (TypeError,json.JSONDecodeError): value=item["value_json"]
            values[_canonical(value)].append(dict(item))
        values={k:v for k,v in values.items() if k}
        if len(values)>1:
            conflicts.append({"field_code":field,"subject_key":subject,"period_key":period,
                "values":[{"canonical_value":k,"facts":v} for k,v in values.items()],
                "status":"requires_professional_resolution"})
    return conflicts

def assemble_report_context(facts: Sequence[Mapping[str,Any]], chapters: Sequence[Mapping[str,Any]], *, require_confirmed: bool=True) -> dict[str,Any]:
    usable=[dict(f) for f in facts if f.get("is_current",True) and (not require_confirmed or f.get("review_status")=="confirmed")]
    index=defaultdict(list)
    for f in usable: index[str(f.get("field_code") or "")].append(f)
    output=[]
    for chapter in chapters:
        codes=list(chapter.get("field_codes") or [])
        output.append({"chapter_code":chapter.get("chapter_code"),"chapter_name":chapter.get("chapter_name"),
            "generation_mode":chapter.get("generation_mode","template"),
            "fields":{str(c):index.get(str(c),[]) for c in codes},
            "missing_field_codes":[c for c in codes if not index.get(str(c))]})
    return {"chapters":output,"fact_count":len(usable),
        "excluded_unconfirmed_count":sum(1 for f in facts if f.get("is_current",True) and f.get("review_status")!="confirmed")}

def build_render_values(facts: Sequence[Mapping[str,Any]]) -> dict[str,Any]:
    return {str(f["field_code"]):f.get("value") for f in facts
        if f.get("is_current",True) and f.get("review_status")=="confirmed" and f.get("field_code")}

def render_docx_template(template_bytes: bytes, field_values: Mapping[str,Any], variable_mapping: Mapping[str,str]) -> bytes:
    from docx import Document
    doc=Document(io.BytesIO(template_bytes))
    def render(p: Any) -> None:
        original=p.text
        if "{{" not in original: return
        def sub(m: re.Match[str]) -> str:
            variable=m.group(1).strip(); code=variable_mapping.get(variable)
            return m.group(0) if code is None or code not in field_values else ("" if field_values[code] is None else str(field_values[code]))
        result=re.sub(r"\{\{\s*([^{}]+?)\s*\}\}",sub,original)
        if result!=original:
            if p.runs:
                p.runs[0].text=result
                for run in p.runs[1:]: run.text=""
            else: p.add_run(result)
    def render_container(container: Any) -> None:
        for p in container.paragraphs: render(p)
        for t in container.tables:
            for row in t.rows:
                for cell in row.cells: render_container(cell)
    render_container(doc)
    for section in doc.sections:
        render_container(section.header); render_container(section.footer)
    output=io.BytesIO(); doc.save(output); return output.getvalue()

def unresolved_docx_variables(template_bytes: bytes, variable_mapping: Mapping[str, str],
                              field_values: Mapping[str, Any]) -> list[str]:
    """Return placeholders that could not be resolved before rendering."""
    from docx import Document
    doc = Document(io.BytesIO(template_bytes))
    found: set[str] = set()
    def scan(container: Any) -> None:
        for paragraph in container.paragraphs:
            found.update(re.findall(r"\\{\\{\\s*([^{}]+?)\\s*\\}\\}", paragraph.text))
        for table in container.tables:
            for row in table.rows:
                for cell in row.cells:
                    scan(cell)
    scan(doc)
    for section in doc.sections:
        scan(section.header)
        scan(section.footer)
    return sorted({name.strip() for name in found
                   if variable_mapping.get(name.strip()) not in field_values})
