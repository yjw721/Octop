"""Project-scoped, versioned appraisal report-template repository."""
from __future__ import annotations

import json
import time
from typing import Any

from octop.infra.asset_review.document_storage import LocalDocumentStorage
from octop.infra.asset_review.documents import AssetReviewDocumentRepository
from octop.infra.asset_review.template_engine import (
    WorkbookImportProfile,
    build_template_import,
)
from octop.infra.db.pool import DatabasePool
from octop.infra.utils.ulid import new_ulid


class AssetReviewTemplateRepository:
    def __init__(self, db: DatabasePool, storage: LocalDocumentStorage | None = None) -> None:
        self._db = db
        self._storage = storage or LocalDocumentStorage()
        self._documents = AssetReviewDocumentRepository(db)

    def import_from_documents(
        self,
        *,
        project_id: str,
        user_id: int,
        template_document_id: str,
        dictionary_document_id: str,
        template_name: str,
        template_code: str,
        business_type: str,
        profile: WorkbookImportProfile | None = None,
    ) -> dict[str, Any]:
        self._documents.require_write_access(project_id, user_id)
        template_doc = self._documents.get_for_user(project_id, template_document_id, user_id)
        dictionary_doc = self._documents.get_for_user(project_id, dictionary_document_id, user_id)
        if template_doc is None or dictionary_doc is None:
            raise LookupError("template or field dictionary document was not found in this project")
        if not str(template_doc["document_name"]).lower().endswith(".docx"):
            raise ValueError("report template source must be a DOCX document")
        if not str(dictionary_doc["document_name"]).lower().endswith(".xlsx"):
            raise ValueError("field dictionary source must be an XLSX workbook")

        manifest = build_template_import(
            docx_bytes=self._storage.get(str(template_doc["storage_key"])),
            dictionary_xlsx_bytes=self._storage.get(str(dictionary_doc["storage_key"])),
            template_name=template_name,
            template_code=template_code,
            business_type=business_type,
            template_document_id=template_document_id,
            dictionary_document_id=dictionary_document_id,
            profile=profile,
        )
        now = int(time.time())
        template_id = new_ulid()
        version_id = new_ulid()
        fields = manifest["field_definitions"]
        mappings = manifest["field_mappings"]
        structure = {
            "template_code": template_code,
            "business_type": business_type,
            "source_document_id": template_document_id,
            "dictionary_document_id": dictionary_document_id,
            "source_format": manifest["source_format"],
            "structure": manifest["structure"],
            "placeholders": manifest["placeholders"],
            "missing_dictionary_fields": manifest["missing_dictionary_fields"],
            "chapter_mappings": manifest["chapter_mappings"],
            "chapter_mapping_status": manifest["chapter_mapping_status"],
            "import_profile": manifest["import_profile"],
        }
        field_mapping = {
            "mappings": mappings,
            "mapping_count": len(mappings),
            "mapped_count": sum(item["mapping_status"] == "mapped" for item in mappings),
            "unmapped_count": sum(item["mapping_status"] != "mapped" for item in mappings),
        }
        with self._db.transaction() as conn:
            existing = conn.execute(
                """SELECT template_id FROM ar_report_templates
                   WHERE project_id = ? AND template_name = ?""",
                (project_id, template_name),
            ).fetchone()
            if existing:
                template_id = str(existing["template_id"])
                latest_version = conn.execute(
                    """SELECT MAX(version_no) AS version_no
                       FROM ar_report_template_versions WHERE template_id = ?""",
                    (template_id,),
                ).fetchone()
                version_no = int(latest_version["version_no"] or 0) + 1
                conn.execute(
                    """UPDATE ar_report_templates
                       SET asset_category = ?, description = ?, status = 'draft', updated_at = ?
                       WHERE template_id = ?""",
                    (business_type, f"Imported from {template_doc['document_name']}", now, template_id),
                )
            else:
                version_no = 1
                conn.execute(
                    """INSERT INTO ar_report_templates
                       (template_id, project_id, template_name, asset_category, description,
                        status, created_by_user_id, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, 'draft', ?, ?, ?)""",
                    (template_id, project_id, template_name, business_type,
                     f"Imported from {template_doc['document_name']}", user_id, now, now),
                )
            conn.execute(
                """INSERT INTO ar_report_template_versions
                   (template_version_id, template_id, version_no, structure_json,
                    field_mapping_json, validation_rules_json, change_log,
                    created_by_user_id, created_at)
                   VALUES (?, ?, ?, ?, ?, '[]', ?, ?, ?)""",
                (version_id, template_id, version_no, json.dumps(structure, ensure_ascii=False),
                 json.dumps(field_mapping, ensure_ascii=False),
                 "Imported from institution DOCX template and XLSX field dictionary",
                 user_id, now),
            )
            for field in fields:
                latest = conn.execute(
                    """SELECT * FROM ar_data_dictionary_fields
                       WHERE project_id = ? AND field_code = ?
                       ORDER BY version_no DESC LIMIT 1""",
                    (project_id, field["field_code"]),
                ).fetchone()
                normalization_json = json.dumps(field.get("normalization") or {}, ensure_ascii=False)
                business_types_json = json.dumps(field.get("applicable_business_types") or [], ensure_ascii=False)
                related_rules_json = json.dumps(field.get("related_rule_ids") or [], ensure_ascii=False)
                expected = {
                    "field_name": field["field_name"],
                    "system_name": field.get("system_name"),
                    "business_definition": field.get("business_definition"),
                    "data_domain": field.get("data_domain"),
                    "data_type": field.get("data_type") or "Text",
                    "unit": field.get("unit"),
                    "currency": field.get("currency"),
                    "precision_scale": field.get("precision_scale"),
                    "nullable": int(bool(field.get("nullable"))),
                    "normalization_json": normalization_json,
                    "sensitivity_level": field.get("sensitivity_level"),
                    "applicable_business_types_json": business_types_json,
                    "source_priority": field.get("source_priority"),
                    "related_rule_ids_json": related_rules_json,
                    "confirmation_status": field.get("confirmation_status") or "pending",
                }
                if latest is not None and all(latest[key] == value for key, value in expected.items()):
                    continue
                version_no = int(latest["version_no"] if latest else 0) + 1
                conn.execute(
                    """INSERT INTO ar_data_dictionary_fields
                       (field_record_id, project_id, field_code, version_no, field_name, system_name,
                        business_definition, data_domain, data_type, unit, currency,
                        precision_scale, nullable, normalization_json, sensitivity_level,
                        applicable_business_types_json, source_priority, related_rule_ids_json,
                        confirmation_status, source_document_id, source_sheet, source_row,
                        created_by_user_id, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (new_ulid(), project_id, field["field_code"], version_no, field["field_name"],
                     field.get("system_name"), field.get("business_definition"),
                     field.get("data_domain"), field.get("data_type") or "Text",
                     field.get("unit"), field.get("currency"), field.get("precision_scale"),
                     bool(field.get("nullable")), normalization_json,
                     field.get("sensitivity_level"), business_types_json,
                     field.get("source_priority"), related_rules_json,
                     field.get("confirmation_status") or "pending", dictionary_document_id,
                     field.get("source_sheet"), field.get("source_row"), user_id, now),
                )
            for mapping in mappings:
                conn.execute(
                    """INSERT INTO ar_template_field_mappings
                       (mapping_record_id, template_version_id, field_code, placeholder_key,
                        source_document_id, source_location_json, extraction_strategy,
                        transform_json, required, human_review_required, confirmation_status,
                        created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, '{}', ?, ?, ?, ?)""",
                    (new_ulid(), version_id, mapping["field_code"], mapping["placeholder_key"],
                     template_document_id,
                     json.dumps(mapping["source_location"], ensure_ascii=False),
                     mapping["extraction_strategy"], bool(mapping["required"]),
                     bool(mapping["human_review_required"]), mapping["confirmation_status"], now),
                )
            conn.execute(
                """INSERT INTO ar_audit_logs
                   (event_id, project_id, actor_user_id, action, target_type, target_id,
                    details_json, created_at)
                   VALUES (?, ?, ?, 'template.imported', 'report_template', ?, ?, ?)""",
                (new_ulid(), project_id, user_id, template_id,
                 json.dumps({
                     "template_code": template_code, "field_count": len(fields),
                     "placeholder_count": len(mappings),
                     "unmapped_count": field_mapping["unmapped_count"],
                 }, ensure_ascii=False), now),
            )
        return self.get_for_user(project_id, template_id, user_id) or {}

    def list_dictionary_fields(self, project_id: str, user_id: int) -> list[dict[str, Any]] | None:
        if self._documents.member_role(project_id, user_id) is None:
            return None
        with self._db.connect() as conn:
            rows = conn.execute(
                """SELECT f.* FROM ar_data_dictionary_fields f
                   JOIN (
                       SELECT field_code, MAX(version_no) AS version_no
                       FROM ar_data_dictionary_fields
                       WHERE project_id = ? GROUP BY field_code
                   ) latest ON latest.field_code = f.field_code
                           AND latest.version_no = f.version_no
                   WHERE f.project_id = ? ORDER BY f.field_code""",
                (project_id, project_id),
            ).fetchall()
        result = []
        for row in rows:
            item = {key: row[key] for key in row.keys()}
            for column, output in (
                ("normalization_json", "normalization"),
                ("applicable_business_types_json", "applicable_business_types"),
                ("related_rule_ids_json", "related_rule_ids"),
            ):
                item[output] = json.loads(item.pop(column) or ("[]" if output != "normalization" else "{}"))
            item["nullable"] = bool(item["nullable"])
            result.append(item)
        return result

    def create_dictionary_field(
        self, *, project_id: str, user_id: int, values: dict[str, Any]
    ) -> dict[str, Any]:
        self._documents.require_write_access(project_id, user_id)
        field_code = str(values["field_code"]).strip()
        field_name = str(values["field_name"]).strip()
        if not field_code or not field_name:
            raise ValueError("field_code and field_name are required")
        now = int(time.time())
        with self._db.transaction() as conn:
            latest = conn.execute(
                """SELECT MAX(version_no) AS version_no FROM ar_data_dictionary_fields
                   WHERE project_id = ? AND field_code = ?""",
                (project_id, field_code),
            ).fetchone()
            version_no = int(latest["version_no"] or 0) + 1
            conn.execute(
                """INSERT INTO ar_data_dictionary_fields
                   (field_record_id, project_id, field_code, version_no, field_name,
                    system_name, business_definition, data_domain, data_type, unit,
                    currency, precision_scale, nullable, normalization_json,
                    sensitivity_level, applicable_business_types_json, source_priority,
                    related_rule_ids_json, confirmation_status, source_document_id, source_sheet, source_row,
                    created_by_user_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (new_ulid(), project_id, field_code, version_no, field_name,
                 values.get("system_name"), values.get("business_definition"),
                 values.get("data_domain"), values.get("data_type") or "Text",
                 values.get("unit"), values.get("currency"), values.get("precision_scale"),
                 bool(values.get("nullable", True)),
                 json.dumps(values.get("normalization") or {}, ensure_ascii=False),
                 values.get("sensitivity_level"),
                 json.dumps(values.get("applicable_business_types") or [], ensure_ascii=False),
                 values.get("source_priority"),
                 json.dumps(values.get("related_rule_ids") or [], ensure_ascii=False),
                 values.get("confirmation_status") or "pending", values.get("source_document_id"),
                 values.get("source_sheet"), values.get("source_row"), user_id, now),
            )
            conn.execute(
                """INSERT INTO ar_audit_logs
                   (event_id, project_id, actor_user_id, action, target_type, target_id,
                    details_json, created_at)
                   VALUES (?, ?, ?, 'dictionary_field.created', 'dictionary_field', ?, ?, ?)""",
                (new_ulid(), project_id, user_id, field_code,
                 json.dumps({"version_no": version_no}, ensure_ascii=False), now),
            )
        fields = self.list_dictionary_fields(project_id, user_id) or []
        return next(item for item in fields if item["field_code"] == field_code)

    def update_mapping(
        self, *, project_id: str, template_id: str, user_id: int,
        placeholder_key: str, field_code: str, confirmation_status: str = "pending",
    ) -> dict[str, Any]:
        self._documents.require_write_access(project_id, user_id)
        if confirmation_status not in {"pending", "confirmed"}:
            raise ValueError("confirmation_status must be pending or confirmed")
        with self._db.transaction() as conn:
            template = conn.execute(
                """SELECT v.template_version_id FROM ar_report_templates t
                   JOIN ar_report_template_versions v ON v.template_id = t.template_id
                   WHERE t.project_id = ? AND t.template_id = ?
                     AND v.version_no = (SELECT MAX(v2.version_no)
                                         FROM ar_report_template_versions v2
                                         WHERE v2.template_id = t.template_id)""",
                (project_id, template_id),
            ).fetchone()
            if template is None:
                raise LookupError("template not found")
            field = conn.execute(
                """SELECT field_code FROM ar_data_dictionary_fields
                   WHERE project_id = ? AND field_code = ?
                   ORDER BY version_no DESC LIMIT 1""",
                (project_id, field_code),
            ).fetchone()
            if field is None:
                raise LookupError("field code is not defined in this project dictionary")
            version_id = str(template["template_version_id"])
            updated = conn.execute(
                """UPDATE ar_template_field_mappings
                   SET field_code = ?, confirmation_status = ?
                   WHERE template_version_id = ? AND placeholder_key = ?""",
                (field_code, confirmation_status, version_id, placeholder_key),
            )
            if updated.rowcount == 0:
                raise LookupError("template placeholder mapping not found")
            rows = conn.execute(
                """SELECT field_code, placeholder_key, source_document_id,
                          source_location_json, extraction_strategy, required,
                          human_review_required, confirmation_status
                   FROM ar_template_field_mappings WHERE template_version_id = ?
                   ORDER BY placeholder_key""",
                (version_id,),
            ).fetchall()
            dictionary_rows = conn.execute(
                """SELECT DISTINCT field_code FROM ar_data_dictionary_fields
                   WHERE project_id = ?""",
                (project_id,),
            ).fetchall()
            dictionary_codes = {item["field_code"] for item in dictionary_rows}
            mappings = [{
                "field_code": row["field_code"],
                "placeholder_key": row["placeholder_key"],
                "source_document_id": row["source_document_id"],
                "source_location": json.loads(row["source_location_json"] or "{}"),
                "extraction_strategy": row["extraction_strategy"],
                "required": bool(row["required"]),
                "human_review_required": bool(row["human_review_required"]),
                "confirmation_status": row["confirmation_status"],
                "mapping_status": "mapped" if row["field_code"] in dictionary_codes else "dictionary_missing",
            } for row in rows]
            mapped_count = sum(item["mapping_status"] == "mapped" for item in mappings)
            field_mapping = {
                "mappings": mappings,
                "mapping_count": len(mappings),
                "mapped_count": mapped_count,
                "unmapped_count": len(mappings) - mapped_count,
            }
            conn.execute(
                """UPDATE ar_report_template_versions SET field_mapping_json = ?
                   WHERE template_version_id = ?""",
                (json.dumps(field_mapping, ensure_ascii=False), version_id),
            )
            conn.execute(
                """INSERT INTO ar_audit_logs
                   (event_id, project_id, actor_user_id, action, target_type, target_id,
                    details_json, created_at)
                   VALUES (?, ?, ?, 'template.mapping_updated', 'report_template', ?, ?, ?)""",
                (new_ulid(), project_id, user_id, template_id,
                 json.dumps({"placeholder_key": placeholder_key, "field_code": field_code,
                             "confirmation_status": confirmation_status}, ensure_ascii=False),
                 int(time.time())),
            )
        return {"template_id": template_id, "placeholder_key": placeholder_key,
                "field_code": field_code, "confirmation_status": confirmation_status}

    def replace_chapter_mappings(
        self, *, project_id: str, template_id: str, user_id: int,
        chapter_mappings: list[dict[str, Any]],
    ) -> dict[str, Any]:
        self._documents.require_write_access(project_id, user_id)
        codes = [str(item["chapter_code"]).strip() for item in chapter_mappings]
        if len(codes) != len(set(codes)):
            raise ValueError("chapter_code values must be unique within a template version")
        with self._db.transaction() as conn:
            version = conn.execute(
                """SELECT v.template_version_id, v.structure_json
                   FROM ar_report_templates t
                   JOIN ar_report_template_versions v ON v.template_id = t.template_id
                   WHERE t.project_id = ? AND t.template_id = ?
                     AND v.version_no = (SELECT MAX(v2.version_no)
                                         FROM ar_report_template_versions v2
                                         WHERE v2.template_id = t.template_id)""",
                (project_id, template_id),
            ).fetchone()
            if version is None:
                raise LookupError("template not found")
            normalized: list[dict[str, Any]] = []
            for item in chapter_mappings:
                required_codes = list(dict.fromkeys(item.get("required_field_codes") or []))
                for field_code in required_codes:
                    exists = conn.execute(
                        """SELECT 1 FROM ar_data_dictionary_fields
                           WHERE project_id = ? AND field_code = ? LIMIT 1""",
                        (project_id, field_code),
                    ).fetchone()
                    if exists is None:
                        raise ValueError(f"chapter references undefined dictionary field: {field_code}")
                normalized.append({
                    "chapter_code": str(item["chapter_code"]).strip(),
                    "chapter_name": str(item["chapter_name"]).strip(),
                    "chapter_attribute": item.get("chapter_attribute"),
                    "required_field_codes": required_codes,
                    "evidence_source": item.get("evidence_source"),
                    "generation_mode": item.get("generation_mode"),
                })
            structure = json.loads(version["structure_json"] or "{}")
            structure["chapter_mappings"] = normalized
            structure["chapter_mapping_status"] = "matched" if normalized else "no_matching_rows"
            conn.execute(
                """UPDATE ar_report_template_versions SET structure_json = ?
                   WHERE template_version_id = ?""",
                (json.dumps(structure, ensure_ascii=False), version["template_version_id"]),
            )
            conn.execute(
                """INSERT INTO ar_audit_logs
                   (event_id, project_id, actor_user_id, action, target_type, target_id,
                    details_json, created_at)
                   VALUES (?, ?, ?, 'template.chapters_updated', 'report_template', ?, ?, ?)""",
                (new_ulid(), project_id, user_id, template_id,
                 json.dumps({"chapter_count": len(normalized)}, ensure_ascii=False),
                 int(time.time())),
            )
        return {"template_id": template_id, "chapter_mappings": normalized,
                "chapter_mapping_status": "matched" if normalized else "no_matching_rows"}

    def validate_for_publish(
        self, *, project_id: str, template_id: str, user_id: int,
    ) -> dict[str, Any] | None:
        if self._documents.member_role(project_id, user_id) is None:
            return None
        with self._db.connect() as conn:
            row = conn.execute(
                """SELECT t.template_id, t.status, v.template_version_id,
                          v.structure_json, v.field_mapping_json
                   FROM ar_report_templates t
                   JOIN ar_report_template_versions v ON v.template_id = t.template_id
                   WHERE t.project_id = ? AND t.template_id = ?
                     AND v.version_no = (SELECT MAX(v2.version_no)
                                         FROM ar_report_template_versions v2
                                         WHERE v2.template_id = t.template_id)""",
                (project_id, template_id),
            ).fetchone()
            if row is None:
                return None
            fields = conn.execute(
                """SELECT f.field_code, f.confirmation_status
                   FROM ar_data_dictionary_fields f
                   JOIN (
                     SELECT field_code, MAX(version_no) AS version_no
                     FROM ar_data_dictionary_fields WHERE project_id = ?
                     GROUP BY field_code
                   ) latest ON latest.field_code = f.field_code
                          AND latest.version_no = f.version_no
                   WHERE f.project_id = ?""",
                (project_id, project_id),
            ).fetchall()
        known_fields = {item["field_code"]: item["confirmation_status"] for item in fields}
        structure = json.loads(row["structure_json"] or "{}")
        field_mapping = json.loads(row["field_mapping_json"] or "{}")
        errors: list[dict[str, str]] = []
        warnings: list[dict[str, str]] = []
        mappings = field_mapping.get("mappings") or []
        if not mappings:
            errors.append({"code": "NO_PLACEHOLDER_MAPPINGS", "message": "模板没有可用的变量映射记录"})
        for mapping in mappings:
            key = str(mapping.get("placeholder_key") or "")
            code = str(mapping.get("field_code") or "")
            if code not in known_fields:
                errors.append({"code": "FIELD_NOT_DEFINED", "message": f"变量 {key} 未关联项目字段字典"})
                continue
            if mapping.get("confirmation_status") != "confirmed":
                warnings.append({"code": "MAPPING_NOT_CONFIRMED", "message": f"变量 {key} 的字段映射尚未专业确认"})
            if known_fields[code] != "confirmed":
                warnings.append({"code": "FIELD_NOT_CONFIRMED", "message": f"字段 {code} 尚未完成字典确认"})
        chapters = structure.get("chapter_mappings") or []
        if not chapters:
            errors.append({"code": "NO_CHAPTER_MAPPINGS", "message": "模板尚未配置报告章节映射"})
        for chapter in chapters:
            for code in chapter.get("required_field_codes") or []:
                if code not in known_fields:
                    errors.append({"code": "CHAPTER_FIELD_NOT_DEFINED", "message": f"章节 {chapter.get('chapter_code')} 引用了未定义字段 {code}"})
        return {
            "template_id": template_id,
            "status": row["status"],
            "valid": not errors,
            "publishable": not errors and not warnings,
            "error_count": len(errors),
            "warning_count": len(warnings),
            "errors": errors,
            "warnings": warnings,
        }

    def publish_template(
        self, *, project_id: str, template_id: str, user_id: int,
    ) -> dict[str, Any]:
        self._documents.require_write_access(project_id, user_id)
        now = int(time.time())
        with self._db.transaction() as conn:
            latest = conn.execute(
                """SELECT v.template_version_id, v.structure_json, v.field_mapping_json
                   FROM ar_report_templates t
                   JOIN ar_report_template_versions v ON v.template_id = t.template_id
                   WHERE t.project_id = ? AND t.template_id = ?
                     AND v.version_no = (SELECT MAX(v2.version_no)
                                         FROM ar_report_template_versions v2
                                         WHERE v2.template_id = t.template_id)""",
                (project_id, template_id),
            ).fetchone()
            if latest is None:
                raise LookupError("template not found")
            field_rows = conn.execute(
                """SELECT f.field_code, f.confirmation_status
                   FROM ar_data_dictionary_fields f
                   JOIN (
                     SELECT field_code, MAX(version_no) AS version_no
                     FROM ar_data_dictionary_fields WHERE project_id = ?
                     GROUP BY field_code
                   ) latest_fields ON latest_fields.field_code = f.field_code
                                  AND latest_fields.version_no = f.version_no
                   WHERE f.project_id = ?""",
                (project_id, project_id),
            ).fetchall()
            field_status = {item["field_code"]: item["confirmation_status"] for item in field_rows}
            template_structure = json.loads(latest["structure_json"] or "{}")
            template_mapping = json.loads(latest["field_mapping_json"] or "{}")
            mappings = template_mapping.get("mappings") or []
            if not mappings or not template_structure.get("chapter_mappings"):
                raise ValueError("template must contain placeholder mappings and chapter mappings")
            for mapping in mappings:
                field_code = mapping.get("field_code")
                if field_code not in field_status:
                    raise ValueError(f"template mapping references undefined field: {field_code}")
                if mapping.get("confirmation_status") != "confirmed" or field_status[field_code] != "confirmed":
                    raise ValueError(f"template mapping or dictionary field is not professionally confirmed: {mapping.get('placeholder_key')}")
            for chapter in template_structure.get("chapter_mappings") or []:
                for field_code in chapter.get("required_field_codes") or []:
                    if field_code not in field_status:
                        raise ValueError(f"chapter references undefined dictionary field: {field_code}")
            updated = conn.execute(
                """UPDATE ar_report_templates SET status = 'published', updated_at = ?
                   WHERE project_id = ? AND template_id = ?""",
                (now, project_id, template_id),
            )
            if updated.rowcount == 0:
                raise LookupError("template not found")
            conn.execute(
                """UPDATE ar_report_template_versions SET published_at = ?
                   WHERE template_version_id = (
                     SELECT v.template_version_id FROM ar_report_template_versions v
                     WHERE v.template_id = ?
                     ORDER BY v.version_no DESC LIMIT 1
                   )""",
                (now, template_id),
            )
            conn.execute(
                """INSERT INTO ar_audit_logs
                   (event_id, project_id, actor_user_id, action, target_type, target_id,
                    details_json, created_at)
                   VALUES (?, ?, ?, 'template.published', 'report_template', ?, '{}', ?)""",
                (new_ulid(), project_id, user_id, template_id, now),
            )
        return {"template_id": template_id, "status": "published", "published_at": now}

    def list_for_user(self, project_id: str, user_id: int) -> list[dict[str, Any]] | None:
        if self._documents.member_role(project_id, user_id) is None:
            return None
        with self._db.connect() as conn:
            rows = conn.execute(
                """SELECT t.template_id, t.project_id, t.template_name, t.asset_category,
                          t.description, t.status, t.created_at, t.updated_at,
                          v.template_version_id, v.version_no, v.structure_json,
                          v.field_mapping_json
                   FROM ar_report_templates t
                   LEFT JOIN ar_report_template_versions v ON v.template_id = t.template_id
                     AND v.version_no = (SELECT MAX(v2.version_no)
                                         FROM ar_report_template_versions v2
                                         WHERE v2.template_id = t.template_id)
                   WHERE t.project_id = ?
                   ORDER BY t.updated_at DESC, t.id DESC""",
                (project_id,),
            ).fetchall()
        return [self._decode(row) for row in rows]

    def get_for_user(self, project_id: str, template_id: str, user_id: int) -> dict[str, Any] | None:
        role = self._documents.member_role(project_id, user_id)
        if role is None:
            return None
        with self._db.connect() as conn:
            row = conn.execute(
                """SELECT t.template_id, t.project_id, t.template_name, t.asset_category,
                          t.description, t.status, t.created_at, t.updated_at,
                          v.template_version_id, v.version_no, v.structure_json,
                          v.field_mapping_json
                   FROM ar_report_templates t
                   LEFT JOIN ar_report_template_versions v ON v.template_id = t.template_id
                     AND v.version_no = (SELECT MAX(v2.version_no)
                                         FROM ar_report_template_versions v2
                                         WHERE v2.template_id = t.template_id)
                   WHERE t.project_id = ? AND t.template_id = ?""",
                (project_id, template_id),
            ).fetchone()
        return self._decode(row) if row else None

    @staticmethod
    def _decode(row: Any) -> dict[str, Any]:
        result = {key: row[key] for key in row.keys()}
        for key in ("structure_json", "field_mapping_json"):
            raw = result.pop(key, None)
            result[key.removesuffix("_json")] = json.loads(raw or "{}")
        return result
