"""Configuration-driven importer for institution asset-review workbooks."""

from __future__ import annotations

import hashlib
import json
import math
import re
import zipfile
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from io import BytesIO
from typing import Any

from openpyxl import load_workbook

from octop.infra.asset_review.configuration_snapshot import (
    build_configuration_snapshot,
)


PROFILE_SCHEMA_VERSION = 3
MAX_WORKBOOK_DIAGNOSTICS = 5000


@dataclass(frozen=True)
class WorkbookImportProfile:
    """Institution-specific workbook conventions, independent of parser logic."""

    sheet_roles: dict[str, tuple[str, ...]] = field(
        default_factory=lambda: {
            "project_scope": ("01_项目范围",),
            "dictionary": ("02_数据字典",),
            "field_mapping": ("03_字段映射",),
            "field_relation": ("04_字段关系",),
            "cel_rule": ("05_CEL审核规则",),
            "calculation_rule": ("06_计算校验规则",),
            "gold_standard_project": ("07_金标准项目",),
            "review_issue_annotation": ("08_审核问题标注",),
            "report_section_mapping": ("09_报告章节映射",),
            "knowledge_base_catalog": ("10_知识库目录",),
            "workflow_permission": ("11_流程与权限",),
            "issue_state_machine": ("12_审核问题状态机",),
            "file_sample": ("13_文件样本清单",),
            "acceptance_metric": ("14_验收指标",),
            "exception": ("15_例外事项",),
            "version_change": ("16_版本变更",),
            "delivery_checklist": ("17_交付检查清单",),
            "controlled_vocabulary": ("19_受控词表",),
            "standard_rule": ("20_准则规则表",),
        }
    )
    required_sheet_roles: tuple[str, ...] = ("dictionary",)
    metadata_sheet_tokens: tuple[str, ...] = ("总览", "填写样例", "说明")
    reference_sheet_tokens: tuple[str, ...] = ("受控词表",)
    responsibility_header: str = "填写责任"
    field_code_columns: tuple[str, ...] = (
        "标准字段编码（Field Code）",
        "标准字段编码",
        "字段编码",
        "Field Code",
    )
    mapping_target_columns: tuple[str, ...] = (
        "目标标准字段编码（Field Code）",
        "目标标准字段编码",
        "目标字段编码",
        "Target Field Code",
    )
    field_name_columns: tuple[str, ...] = (
        "英文/系统字段名（可选）",
        "系统字段名",
        "英文名称",
        "字段英文名称",
        "系统变量名",
        "English Name",
    )
    chapter_field_code_columns: tuple[str, ...] = (
        "所需统一字段编码",
        "required_field_codes",
        "field_codes",
        "Required Field Codes",
    )
    status_column_priority: tuple[str, ...] = (
        "专业确认状态",
        "确认状态",
        "核验状态",
        "规则状态",
        "标注状态",
        "质量状态",
        "当前有效状态",
        "是否通过",
        "状态",
    )
    key_column_tokens: tuple[str, ...] = ("id", "编码", "编号", "code")
    role_key_columns: dict[str, tuple[str, ...]] = field(
        default_factory=lambda: {
            "dictionary": ("标准字段编码（Field Code）", "标准字段编码", "字段编码", "Field Code"),
            "field_mapping": ("字段映射编码（Mapping Code）", "映射ID", "Mapping ID", "Mapping Key"),
        }
    )
    role_composite_key_columns: dict[str, tuple[tuple[str, ...], ...]] = field(
        default_factory=lambda: {
            "report_section_mapping": (("模板ID", "模板编码", "Template ID"), ("章节编码", "Chapter Code")),
            "controlled_vocabulary": (("词表类型",), ("取值",)),
        }
    )
    reference_columns: dict[str, dict[str, tuple[str, ...]]] = field(
        default_factory=lambda: {
            "dictionary": {
                "cel_rule": ("关联规则ID",),
                "standard_rule": ("关联规则ID",),
            },
            "field_mapping": {"file_sample": ("样本文件ID",)},
            "field_relation": {
                "dictionary": ("源字段编码/字段组", "源字段编码", "目标字段编码"),
                "cel_rule": ("关联规则ID",),
                "standard_rule": ("关联规则ID",),
            },
            "cel_rule": {"gold_standard_project": ("金标准案例ID",)},
            "calculation_rule": {"dictionary": ("输入字段编码",)},
            "review_issue_annotation": {"gold_standard_project": ("case_id",)},
            "report_section_mapping": {
                "cel_rule": ("章节审核规则ID",),
                "standard_rule": ("章节审核规则ID",),
                "gold_standard_project": ("示范样本ID",),
            },
            "file_sample": {
                "gold_standard_project": ("case_id",),
                "cel_rule": ("关联字段/规则/标注ID",),
                "standard_rule": ("关联字段/规则/标注ID",),
            },
            "exception": {
                "cel_rule": ("关联规则ID",),
                "gold_standard_project": ("关联金标准case_id",),
                "standard_rule": ("关联规则ID",),
            },
        }
    )
    reference_prefixes: dict[str, dict[str, tuple[str, ...]]] = field(
        default_factory=lambda: {
            "dictionary": {
                "cel_rule": ("RULE-",),
                "standard_rule": ("STD-",),
            },
            "field_mapping": {
                "file_sample": ("FILE-", "FILE_", "EXAMPLE_FILE_"),
            },
            "field_relation": {
                "cel_rule": ("RULE-",),
                "standard_rule": ("STD-",),
            },
            "cel_rule": {
                "gold_standard_project": ("CASE-", "CASE_", "EXAMPLE_CASE_"),
            },
            "review_issue_annotation": {
                "gold_standard_project": ("CASE-", "CASE_", "EXAMPLE_CASE_"),
            },
            "report_section_mapping": {
                "cel_rule": ("RULE-",),
                "standard_rule": ("STD-",),
                "gold_standard_project": ("CASE-", "CASE_", "EXAMPLE_CASE_"),
            },
            "file_sample": {
                "gold_standard_project": ("CASE-", "CASE_", "EXAMPLE_CASE_"),
                "cel_rule": ("RULE-",),
                "standard_rule": ("STD-",),
            },
            "exception": {
                "cel_rule": ("RULE-",),
                "gold_standard_project": ("CASE-", "CASE_", "EXAMPLE_CASE_"),
                "standard_rule": ("STD-",),
            },
        }
    )
    header_scan_rows: int = 8
    minimum_header_columns: int = 3
    minimum_data_columns: int = 2
    fallback_key_column_count: int = 2
    max_workbook_bytes: int = 20 * 1024 * 1024
    max_sheets: int = 80
    max_rows_per_sheet: int = 20_000
    max_total_items: int = 50_000

    @classmethod
    def from_mapping(
        cls, raw: dict[str, Any] | WorkbookImportProfile | None
    ) -> WorkbookImportProfile:
        if raw is None:
            return cls()
        if isinstance(raw, cls):
            raw = {
                name: getattr(raw, name)
                for name in cls.__dataclass_fields__
            }
        if not isinstance(raw, dict):
            raise ValueError("asset_review_workbook configuration must be an object")
        unknown_fields = set(raw).difference(cls.__dataclass_fields__)
        if unknown_fields:
            raise ValueError(
                "asset_review_workbook contains unknown fields: "
                + ", ".join(sorted(str(name) for name in unknown_fields))
            )
        defaults = cls()

        def strings(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
            value = raw.get(name, default)
            if isinstance(value, str):
                value = [value]
            if not isinstance(value, (list, tuple)):
                raise ValueError(f"asset_review_workbook.{name} must be a string or list")
            normalized: list[str] = []
            for item in value:
                if not isinstance(item, str):
                    raise ValueError(f"asset_review_workbook.{name} entries must be strings")
                item = item.strip()
                if item:
                    normalized.append(item)
            return tuple(normalized)

        roles_raw = raw.get("sheet_roles")
        if roles_raw is None:
            roles_raw = defaults.sheet_roles
            roles: dict[str, tuple[str, ...]] = dict(defaults.sheet_roles)
        else:
            # An explicit role map is authoritative; do not silently retain
            # legacy aliases that the institution did not configure.
            roles = {}
        if not isinstance(roles_raw, dict):
            raise ValueError("asset_review_workbook.sheet_roles must be an object")
        for role, aliases in roles_raw.items():
            if not isinstance(role, str) or not role.strip():
                raise ValueError("asset_review_workbook sheet role names must be non-empty strings")
            if isinstance(aliases, str):
                aliases = [aliases]
            if not isinstance(aliases, (list, tuple)):
                raise ValueError(f"asset_review_workbook.sheet_roles.{role} must be a list")
            normalized_aliases: list[str] = []
            for alias in aliases:
                if not isinstance(alias, str):
                    raise ValueError(
                        f"asset_review_workbook.sheet_roles.{role} aliases must be strings"
                    )
                alias = alias.strip()
                if alias:
                    normalized_aliases.append(alias)
            role_name = role.strip()
            if normalized_aliases:
                roles[role_name] = tuple(normalized_aliases)
            else:
                roles.pop(role_name, None)
        default_role_key_columns = {
            role: columns
            for role, columns in defaults.role_key_columns.items()
            if role in roles
        }
        role_key_columns_raw = raw.get("role_key_columns", default_role_key_columns)
        if not isinstance(role_key_columns_raw, dict):
            raise ValueError("asset_review_workbook.role_key_columns must be an object")
        role_key_columns: dict[str, tuple[str, ...]] = {}
        for role, columns in role_key_columns_raw.items():
            if not isinstance(role, str) or not role.strip():
                raise ValueError(
                    "asset_review_workbook.role_key_columns names must be non-empty strings"
                )
            role_name = role.strip()
            if role_name not in roles:
                raise ValueError(
                    f"asset_review_workbook.role_key_columns references unknown role: {role_name}"
                )
            if isinstance(columns, str):
                columns = [columns]
            if not isinstance(columns, (list, tuple)):
                raise ValueError(
                    f"asset_review_workbook.role_key_columns.{role_name} must be a string or list"
                )
            normalized_columns: list[str] = []
            for column in columns:
                if not isinstance(column, str):
                    raise ValueError(
                        "asset_review_workbook.role_key_columns."
                        f"{role_name} entries must be strings"
                    )
                column = column.strip()
                if column:
                    normalized_columns.append(column)
            if normalized_columns:
                role_key_columns[role_name] = tuple(normalized_columns)
        default_composite_keys = {
            role: groups
            for role, groups in defaults.role_composite_key_columns.items()
            if role in roles
        }
        composite_keys_raw = raw.get(
            "role_composite_key_columns", default_composite_keys
        )
        if not isinstance(composite_keys_raw, dict):
            raise ValueError(
                "asset_review_workbook.role_composite_key_columns must be an object"
            )
        role_composite_key_columns: dict[str, tuple[tuple[str, ...], ...]] = {}
        for role, groups in composite_keys_raw.items():
            if not isinstance(role, str) or role not in roles:
                raise ValueError(
                    "asset_review_workbook.role_composite_key_columns references unknown role"
                )
            if not isinstance(groups, (list, tuple)) or not groups:
                raise ValueError(
                    f"asset_review_workbook.role_composite_key_columns.{role} must be a list"
                )
            normalized_groups: list[tuple[str, ...]] = []
            for group in groups:
                if isinstance(group, str):
                    group = [group]
                if not isinstance(group, (list, tuple)) or not group:
                    raise ValueError(
                        f"asset_review_workbook.role_composite_key_columns.{role} "
                        "components must be non-empty lists"
                    )
                aliases = tuple(
                    value.strip()
                    for value in group
                    if isinstance(value, str) and value.strip()
                )
                if len(aliases) != len(group):
                    raise ValueError(
                        f"asset_review_workbook.role_composite_key_columns.{role} "
                        "aliases must be non-empty strings"
                    )
                normalized_groups.append(aliases)
            role_composite_key_columns[role] = tuple(normalized_groups)

        reference_columns_raw = raw.get("reference_columns")
        if reference_columns_raw is None:
            reference_columns_raw = {
                role: {
                    target_role: columns
                    for target_role, columns in targets.items()
                    if target_role in roles
                }
                for role, targets in defaults.reference_columns.items()
                if role in roles
            }
        if not isinstance(reference_columns_raw, dict):
            raise ValueError("asset_review_workbook.reference_columns must be an object")
        reference_columns: dict[str, dict[str, tuple[str, ...]]] = {}
        for source_role, targets in reference_columns_raw.items():
            if not isinstance(source_role, str) or source_role not in roles:
                raise ValueError(
                    "asset_review_workbook.reference_columns references an unknown source role"
                )
            if not isinstance(targets, dict):
                raise ValueError(
                    f"asset_review_workbook.reference_columns.{source_role} must be an object"
                )
            normalized_targets: dict[str, tuple[str, ...]] = {}
            for target_role, columns in targets.items():
                if not isinstance(target_role, str) or target_role not in roles:
                    raise ValueError(
                        "asset_review_workbook.reference_columns."
                        f"{source_role} references an unknown target role"
                    )
                if isinstance(columns, str):
                    columns = [columns]
                if not isinstance(columns, (list, tuple)):
                    raise ValueError(
                        "asset_review_workbook.reference_columns."
                        f"{source_role}.{target_role} must be a string or list"
                    )
                normalized_columns = tuple(
                    column.strip()
                    for column in columns
                    if isinstance(column, str) and column.strip()
                )
                if len(normalized_columns) != len(columns):
                    raise ValueError(
                        "asset_review_workbook.reference_columns."
                        f"{source_role}.{target_role} entries must be non-empty strings"
                    )
                if normalized_columns:
                    normalized_targets[target_role] = normalized_columns
            if normalized_targets:
                reference_columns[source_role] = normalized_targets

        reference_prefixes_raw = raw.get("reference_prefixes")
        if reference_prefixes_raw is None:
            reference_prefixes_raw = {
                role: {
                    target_role: prefixes
                    for target_role, prefixes in targets.items()
                    if target_role in roles
                }
                for role, targets in defaults.reference_prefixes.items()
                if role in roles
            }
        if not isinstance(reference_prefixes_raw, dict):
            raise ValueError("asset_review_workbook.reference_prefixes must be an object")
        reference_prefixes: dict[str, dict[str, tuple[str, ...]]] = {}
        for source_role, targets in reference_prefixes_raw.items():
            if not isinstance(source_role, str) or source_role not in roles:
                raise ValueError(
                    "asset_review_workbook.reference_prefixes references an unknown source role"
                )
            if not isinstance(targets, dict):
                raise ValueError(
                    f"asset_review_workbook.reference_prefixes.{source_role} must be an object"
                )
            normalized_targets: dict[str, tuple[str, ...]] = {}
            for target_role, prefixes in targets.items():
                if not isinstance(target_role, str) or target_role not in roles:
                    raise ValueError(
                        "asset_review_workbook.reference_prefixes."
                        f"{source_role} references an unknown target role"
                    )
                if isinstance(prefixes, str):
                    prefixes = [prefixes]
                if not isinstance(prefixes, (list, tuple)):
                    raise ValueError(
                        "asset_review_workbook.reference_prefixes."
                        f"{source_role}.{target_role} must be a string or list"
                    )
                normalized_prefixes = tuple(
                    prefix.strip()
                    for prefix in prefixes
                    if isinstance(prefix, str) and prefix.strip()
                )
                if len(normalized_prefixes) != len(prefixes):
                    raise ValueError(
                        "asset_review_workbook.reference_prefixes."
                        f"{source_role}.{target_role} entries must be non-empty strings"
                    )
                if normalized_prefixes:
                    normalized_targets[target_role] = normalized_prefixes
            if normalized_targets:
                reference_prefixes[source_role] = normalized_targets

        limits: dict[str, int] = {
        for name in (
            "header_scan_rows",
            "minimum_header_columns",
            "minimum_data_columns",
            "fallback_key_column_count",
            "max_workbook_bytes",
            "max_sheets",
            "max_rows_per_sheet",
            "max_total_items",
        ):
            value = raw.get(name, getattr(defaults, name))
            if type(value) is not int:
                raise ValueError(f"asset_review_workbook.{name} must be an integer")
            limits[name] = value
        if any(value < 1 for value in limits.values()):
            raise ValueError("asset_review_workbook limits must be positive")
        absolute_limits = {
            "header_scan_rows": 64,
            "minimum_header_columns": 256,
            "minimum_data_columns": 256,
            "fallback_key_column_count": 256,
            "max_workbook_bytes": 100 * 1024 * 1024,
            "max_sheets": 80,
            "max_rows_per_sheet": 20_000,
            "max_total_items": 50_000,
        }
        exceeded = [
            name for name, maximum in absolute_limits.items() if limits[name] > maximum
        ]
        if exceeded:
            raise ValueError(
                "asset_review_workbook limits exceed hard safety ceilings: "
                + ", ".join(sorted(exceeded))
            )
        required = strings("required_sheet_roles", defaults.required_sheet_roles)
        unknown = set(required).difference(roles)
        if unknown:
            raise ValueError(
                "asset_review_workbook.required_sheet_roles references unknown roles: "
                + ", ".join(sorted(unknown))
            )
        responsibility_header = raw.get(
            "responsibility_header", defaults.responsibility_header
        )
        if not isinstance(responsibility_header, str) or not responsibility_header.strip():
            raise ValueError(
                "asset_review_workbook.responsibility_header must be a non-empty string"
            )
        return cls(
            sheet_roles=roles,
            required_sheet_roles=required,
            metadata_sheet_tokens=strings("metadata_sheet_tokens", defaults.metadata_sheet_tokens),
            reference_sheet_tokens=strings(
                "reference_sheet_tokens", defaults.reference_sheet_tokens
            ),
            responsibility_header=responsibility_header.strip(),
            field_code_columns=strings("field_code_columns", defaults.field_code_columns),
            mapping_target_columns=strings(
                "mapping_target_columns", defaults.mapping_target_columns
            ),
            field_name_columns=strings("field_name_columns", defaults.field_name_columns),
            chapter_field_code_columns=strings(
                "chapter_field_code_columns", defaults.chapter_field_code_columns
            ),
            status_column_priority=strings(
                "status_column_priority", defaults.status_column_priority
            ),
            key_column_tokens=strings("key_column_tokens", defaults.key_column_tokens),
            role_key_columns=role_key_columns,
            role_composite_key_columns=role_composite_key_columns,
            reference_columns=reference_columns,
            reference_prefixes=reference_prefixes,
            **limits,
        )


def _sheet_role(title: str, profile: WorkbookImportProfile) -> str | None:
    normalized = title.casefold()
    matches = {
        role
        for role, aliases in profile.sheet_roles.items()
        if any(alias.casefold() in normalized for alias in aliases)
    }
    if len(matches) > 1:
        raise ValueError(f"工作表 {title} 同时匹配多个业务角色：{', '.join(sorted(matches))}")
    return next(iter(matches), None)


def _is_meta_sheet(title: str, profile: WorkbookImportProfile) -> bool:
    normalized = title.casefold()
    return any(token.casefold() in normalized for token in profile.metadata_sheet_tokens)


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    return str(value)


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _header_row_index(
    rows: list[tuple[Any, ...]], title: str, profile: WorkbookImportProfile
) -> int:
    if any(token.casefold() in title.casefold() for token in profile.reference_sheet_tokens):
        return 0
    for index, row in enumerate(rows[: profile.header_scan_rows]):
        if row and _text(row[0]) == profile.responsibility_header:
            header_index = index + 1
            if header_index < len(rows):
                return header_index
    for index, row in enumerate(rows[: profile.header_scan_rows]):
        if sum(bool(_text(value)) for value in row) >= profile.minimum_header_columns:
            return index
    raise ValueError(f"工作表 {title} 未识别到有效表头")


def _key_column_indices(
    headers: list[str],
    data_rows: list[tuple[Any, ...]],
    profile: WorkbookImportProfile,
    *,
    role: str | None = None,
) -> list[int]:
    composite_groups = profile.role_composite_key_columns.get(role or "", ())
    if composite_groups:
        composite_indices: list[int] = []
        for aliases in composite_groups:
            accepted = {alias.casefold() for alias in aliases}
            matches = [
                index for index, header in enumerate(headers) if header.casefold() in accepted
            ]
            if len(matches) != 1:
                raise ValueError(
                    f"工作表业务角色 {role} 缺少唯一的复合身份列：{' / '.join(aliases)}"
                )
            composite_indices.append(matches[0])
        if len(set(composite_indices)) != len(composite_indices):
            raise ValueError(f"工作表业务角色 {role} 的复合身份列发生重叠")
        return composite_indices

    preferred = {
        column.casefold() for column in profile.role_key_columns.get(role or "", ())
    }
    preferred_indices = [
        index for index, header in enumerate(headers) if header.casefold() in preferred
    ]
    if len(preferred_indices) > 1:
        raise ValueError(f"工作表业务角色 {role} 存在多个配置的记录身份列")
    if preferred_indices:
        return preferred_indices
    if preferred:
        if role == "dictionary":
            field_codes = {column.casefold() for column in profile.field_code_columns}
            field_code_indices = [
                index for index, header in enumerate(headers) if header.casefold() in field_codes
            ]
            if len(field_code_indices) > 1:
                raise ValueError(f"工作表业务角色 {role} 存在多个字段编码身份列")
            if field_code_indices:
                return field_code_indices
        raise ValueError(f"工作表业务角色 {role} 缺少配置的记录身份列")
    candidates = [
        index
        for index, header in enumerate(headers)
        if any(token.casefold() in header.casefold() for token in profile.key_column_tokens)
    ]
    if candidates:
        scored = []
        for index in candidates:
            values = {
                _text(row[index]) for row in data_rows if index < len(row) and _text(row[index])
            }
            scored.append((len(values), -index, index))
        return [max(scored)[2]]
    return list(range(min(profile.fallback_key_column_count, len(headers))))


def _item_key(
    headers: list[str], payload: dict[str, Any], row_number: int, key_indices: list[int]
) -> str:
    parts = [
        f"{headers[index]}={_text(payload.get(headers[index]))}"
        for index in key_indices
        if index < len(headers) and _text(payload.get(headers[index]))
    ]
    return "|".join(parts) if parts else f"row:{row_number}"


def _source_status(
    headers: list[str], payload: dict[str, Any], profile: WorkbookImportProfile
) -> str:
    for header in profile.status_column_priority:
        if header in headers:
            return _text(payload.get(header))
    return ""


def validate_xlsx_container(content: bytes) -> None:
    """Public ZIP safety preflight for all XLSX document parsing paths."""
    _validate_xlsx_container(content)


def _validate_xlsx_container(content: bytes) -> None:
    """Reject oversized or ambiguous ZIP containers before openpyxl expands them."""
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > 2048:
                raise ValueError("工作簿压缩包成员数量超过安全上限（2048个）")
            names = [entry.filename for entry in entries]
            if len(names) != len(set(names)):
                raise ValueError("工作簿压缩包包含重复成员路径")
            if not {"[Content_Types].xml", "xl/workbook.xml"}.issubset(names):
                raise ValueError("文件不是有效的 XLSX 工作簿容器")
            total_uncompressed = 0
            for entry in entries:
                if entry.flag_bits & 0x1:
                    raise ValueError("工作簿压缩包不允许包含加密成员")
                if entry.file_size > 128 * 1024 * 1024:
                    raise ValueError("工作簿单个压缩成员解压后超过安全上限")
                total_uncompressed += entry.file_size
                if total_uncompressed > 128 * 1024 * 1024:
                    raise ValueError("工作簿压缩包总解压体积超过安全上限（128 MiB）")
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError) as exc:
        raise ValueError("无法读取 Excel 工作簿，请检查文件是否损坏或格式是否正确") from exc


def _split_reference_values(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        values = [str(item) for item in value if item is not None]
    else:
        values = [str(value)]
    return [
        token.strip()
        for value_text in values
        for token in re.split(r"[,，;；、|｜\n]+", value_text)
        if token.strip()
    ]


def _cross_reference_diagnostics(
    items: list[dict[str, Any]], profile: WorkbookImportProfile
) -> list[dict[str, Any]]:
    """Validate configured V2.2 cross-sheet references without guessing identifiers."""
    identities: dict[str, set[str]] = defaultdict(set)
    for item in items:
        role = item.get("sheet_role")
        if not role:
            continue
        identity = (
            _text(item.get("canonical_field_code"))
            if role == "dictionary"
            else _text(item.get("item_key")).partition("=")[2]
        )
        if identity:
            identities[role].add(identity.casefold())

    diagnostics: list[dict[str, Any]] = []
    for source_role, target_roles in profile.reference_columns.items():
        for item in items:
            if item.get("sheet_role") != source_role:
                continue
            payload = item.get("payload") or {}
            if not isinstance(payload, dict):
                continue
            normalized_payload = {
                str(key).casefold(): value for key, value in payload.items()
            }
            for target_role, columns in target_roles.items():
                seen_references: set[str] = set()
                for column in columns:
                    raw_value = normalized_payload.get(column.casefold())
                    prefixes = profile.reference_prefixes.get(source_role, {}).get(
                        target_role, ()
                    )
                    for reference in _split_reference_values(raw_value):
                        if prefixes and not reference.casefold().startswith(
                            tuple(prefix.casefold() for prefix in prefixes)
                        ):
                            continue
                        normalized_reference = reference.casefold()
                        if normalized_reference in seen_references:
                            continue
                        seen_references.add(normalized_reference)
                        if normalized_reference in identities.get(target_role, set()):
                            continue
                        diagnostics.append(
                            {
                                "sheet_name": item["sheet_name"],
                                "row_number": item["row_number"],
                                "code": "unknown_cross_sheet_reference",
                                "severity": "error",
                                "blocking": True,
                                "target_role": target_role,
                                "reference": reference,
                                "reference_column": column,
                                "message": (
                                    f"{source_role} 引用的 {target_role} 标识 "
                                    f"{reference} 不存在"
                                ),
                            }
                        )
    return diagnostics


def parse_standard_workbook(
    content: bytes,
    filename: str,
    profile: WorkbookImportProfile | dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Parse a workbook into a reviewable draft; no imported row is auto-approved.

    Headers are discovered per sheet, source column names and row numbers are
    retained, and explanatory/example tabs are excluded.
    """
    import_profile = WorkbookImportProfile.from_mapping(profile)
    if not content:
        raise ValueError("工作簿内容为空")
    if len(content) > import_profile.max_workbook_bytes:
        raise ValueError("工作簿超过配置的导入大小上限")
    if not filename.lower().endswith(".xlsx"):
        raise ValueError("目前仅支持 .xlsx 格式的机构填报工作簿")
    _validate_xlsx_container(content)

    try:
        workbook = load_workbook(BytesIO(content), read_only=True, data_only=False)
    except Exception as exc:
        raise ValueError("无法读取 Excel 工作簿，请检查文件是否损坏或格式是否正确") from exc

    try:
        if len(workbook.sheetnames) > import_profile.max_sheets:
            raise ValueError("工作簿工作表数量超过配置的限制")
        sheet_roles = {
            name: _sheet_role(name.strip(), import_profile) for name in workbook.sheetnames
        }
        available_roles = {role for role in sheet_roles.values() if role is not None}
        missing_roles = [
            role for role in import_profile.required_sheet_roles if role not in available_roles
        ]
        if missing_roles:
            raise ValueError("缺少必要工作表角色：" + ", ".join(missing_roles))

        items: list[dict[str, Any]] = []
        sheet_summaries: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []
        seen_keys: dict[str, set[str]] = defaultdict(set)

        for worksheet in workbook.worksheets:
            title = worksheet.title.strip()
            if _is_meta_sheet(title, import_profile):
                continue
            # Guard before materializing worksheet rows: read_only mode limits
            # cell objects, but list(iter_rows()) can still exhaust memory on a
            # maliciously inflated worksheet dimension.
            if (
                worksheet.max_row
                and worksheet.max_row
                > import_profile.max_rows_per_sheet + import_profile.header_scan_rows
            ):
                raise ValueError(f"工作表 {title} 数据行超过限制（配置上限：{import_profile.max_rows_per_sheet}）")
            if worksheet.max_column and worksheet.max_column > 256:
                raise ValueError(f"工作表 {title} 列数超过安全上限（256列）")
            if (
                worksheet.max_row
                and worksheet.max_column
                and worksheet.max_row * worksheet.max_column > 250_000
            ):
                raise ValueError(f"工作表 {title} 单元格规模超过安全上限（250000个）")
            rows = list(worksheet.iter_rows(values_only=True))
            if not rows:
                continue
            header_index = _header_row_index(rows, title, import_profile)
            headers = [_text(value) for value in rows[header_index]]
            while headers and not headers[-1]:
                headers.pop()
            normalized_headers = [header.casefold() for header in headers if header]
            if len(normalized_headers) != len(set(normalized_headers)):
                raise ValueError(f"工作表 {title} 存在重复列名，无法安全建立字段映射")
            if (
                not headers
                or sum(bool(header) for header in headers) < import_profile.minimum_data_columns
            ):
                warnings.append(
                    {
                        "sheet_name": title,
                        "row_number": header_index + 1,
                        "code": "invalid_header",
                        "message": "有效表头列不足",
                    }
                )
                continue

            responsibility = []
            if header_index > 0:
                preceding = rows[header_index - 1]
                if preceding and _text(preceding[0]) == import_profile.responsibility_header:
                    responsibility = [_text(value) for value in preceding[: len(headers)]]

            first_data_index = header_index + 1
            if (
                header_index > 0
                and rows[header_index - 1]
                and _text(rows[header_index - 1][0]) == import_profile.responsibility_header
            ):
                first_data_index += 1

            sheet_count = 0
            data_rows = rows[first_data_index:]
            role = sheet_roles.get(worksheet.title)
            key_indices = _key_column_indices(
                headers, data_rows, import_profile, role=role
            )
            if len(rows) - first_data_index > import_profile.max_rows_per_sheet:
                raise ValueError(f"工作表 {title} 数据行超过限制")

            for row_index in range(first_data_index, len(rows)):
                row = rows[row_index]
                values = list(row[: len(headers)])
                if not any(value is not None and _text(value) for value in values):
                    continue
                payload = {
                    header: _json_value(values[column_index])
                    for column_index, header in enumerate(headers)
                    if header
                }
                key = _item_key(headers, payload, row_index + 1, key_indices)
                canonical_field_code = ""
                if role == "dictionary":
                    canonical_field_code = next(
                        (
                            _text(payload.get(column))
                            for column in import_profile.field_code_columns
                            if _text(payload.get(column))
                        ),
                        "",
                    )
                    if canonical_field_code:
                        # Dictionary identity is the canonical field code, not an
                        # auxiliary mapping ID or another descriptive identifier.
                        key = f"字段编码={canonical_field_code}"
                if key.startswith("row:"):
                    warnings.append(
                        {
                            "sheet_name": title,
                            "row_number": row_index + 1,
                            "code": "missing_item_key",
                            "severity": "error",
                            "blocking": True,
                            "message": "该行缺少稳定业务标识，已使用工作表行号作为临时标识",
                        }
                    )
                identity_scope = role or title
                if key in seen_keys[identity_scope]:
                    warnings.append(
                        {
                            "sheet_name": title,
                            "row_number": row_index + 1,
                            "code": "duplicate_item_key",
                            "severity": "error",
                            "blocking": True,
                            "message": f"标识 {key} 在本工作表重复出现",
                        }
                    )
                seen_keys[identity_scope].add(key)
                items.append(
                    {
                        "sheet_name": title,
                        "sheet_role": role,
                        "canonical_field_code": canonical_field_code,
                        "row_number": row_index + 1,
                        "item_key": key,
                        "payload": payload,
                        "responsibility": responsibility,
                        "source_status": _source_status(headers, payload, import_profile),
                        "review_state": "pending",
                    }
                )
                sheet_count += 1
                if len(items) > import_profile.max_total_items:
                    raise ValueError("工作簿有效数据行总数超过配置的限制")

            sheet_summaries.append(
                {
                    "sheet_name": title,
                    "header_row": header_index + 1,
                    "column_count": len(headers),
                    "item_count": sheet_count,
                    "headers": headers,
                }
            )

        if not items:
            raise ValueError("工作簿中没有发现可导入的数据行")

        dictionary = {
            _text(
                next(
                    (
                        item["payload"].get(column)
                        for column in import_profile.field_code_columns
                        if _text(item["payload"].get(column))
                    ),
                    "",
                )
            ).casefold()
            for item in items
            if item.get("sheet_role") == "dictionary"
        }
        dictionary.discard("")
        for item in items:
            if item.get("sheet_role") != "field_mapping":
                continue
            target = _text(
                next(
                    (
                        item["payload"].get(column)
                        for column in import_profile.mapping_target_columns
                        if _text(item["payload"].get(column))
                    ),
                    "",
                )
            )
            if target and target.casefold() not in dictionary:
                warnings.append(
                    {
                        "sheet_name": item["sheet_name"],
                        "row_number": item["row_number"],
                        "code": "unknown_dictionary_reference",
                        "severity": "error",
                        "blocking": True,
                        "message": f"目标字段编码 {target} 未在字典角色工作表中找到",
                    }
                )
        for item in items:
            if item.get("sheet_role") != "report_section_mapping":
                continue
            payload = item.get("payload") or {}
            if not isinstance(payload, dict):
                continue
            raw_codes = next(
                (
                    payload.get(column)
                    for column in import_profile.chapter_field_code_columns
                    if payload.get(column) not in (None, "")
                ),
                "",
            )
            referenced_codes = _split_reference_values(raw_codes)
            for field_code in referenced_codes:
                if field_code.casefold() not in dictionary:
                    warnings.append(
                        {
                            "sheet_name": item["sheet_name"],
                            "row_number": item["row_number"],
                            "code": "unknown_dictionary_reference",
                            "severity": "error",
                            "blocking": True,
                            "message": f"报告章节引用字段编码 {field_code} 未在字典角色工作表中找到",
                        }
                    )

        warnings.extend(_cross_reference_diagnostics(items, import_profile))

        counts = Counter(item["sheet_name"] for item in items)
        role_item_counts = Counter(
            item["sheet_role"] for item in items if item.get("sheet_role")
        )
        role_sheet_counts = Counter(
            role for role in sheet_roles.values() if role is not None
        )
        role_coverage = {
            role: {
                "sheet_count": role_sheet_counts.get(role, 0),
                "item_count": role_item_counts.get(role, 0),
                "present": role_sheet_counts.get(role, 0) > 0,
            }
            for role in import_profile.sheet_roles
        }
        diagnostic_count = len(warnings)
        error_count = sum(
            1 for diagnostic in warnings if diagnostic.get("severity") == "error"
        )
        blocking_error_count = sum(
            1 for diagnostic in warnings if diagnostic.get("blocking") is True
        )
        diagnostics_truncated = diagnostic_count > MAX_WORKBOOK_DIAGNOSTICS
        if diagnostics_truncated:
            warnings = warnings[: MAX_WORKBOOK_DIAGNOSTICS - 1] + [
                {
                    "code": "diagnostics_truncated",
                    "severity": "error",
                    "blocking": True,
                    "message": (
                        f"诊断总数为 {diagnostic_count}，仅保留前 "
                        f"{MAX_WORKBOOK_DIAGNOSTICS - 1} 条；请分批修正后重新导入"
                    ),
                }
            ]
        profile_configuration = json.loads(
            json.dumps(
                asdict(import_profile),
                ensure_ascii=False,
                allow_nan=False,
            )
        )
        profile_snapshot = build_configuration_snapshot(
            profile_configuration,
            schema_version=PROFILE_SCHEMA_VERSION,
        )
        reference_graph = [
            {
                "source_role": source_role,
                "target_role": target_role,
                "columns": list(columns),
                "prefixes": list(
                    import_profile.reference_prefixes.get(source_role, {}).get(
                        target_role, ()
                    )
                ),
            }
            for source_role, targets in import_profile.reference_columns.items()
            for target_role, columns in targets.items()
        ]
        summary = {
            "filename": filename,
            "sha256": hashlib.sha256(content).hexdigest(),
            "profile_schema_version": profile_snapshot["schema_version"],
            "profile_snapshot": profile_snapshot["configuration"],
            "profile_sha256": profile_snapshot["sha256"],
            "sheet_count": len(sheet_summaries),
            "item_count": len(items),
            "pending_count": len(items),
            "warning_count": diagnostic_count,
            "diagnostics_returned_count": len(warnings),
            "diagnostics_truncated": diagnostics_truncated,
            "error_count": error_count + int(diagnostics_truncated),
            "blocking_error_count": blocking_error_count + int(diagnostics_truncated),
            "sheet_counts": dict(counts),
            "sheets": sheet_summaries,
            "warnings": warnings,
            "excluded_sheets": [
                name for name in workbook.sheetnames if _is_meta_sheet(name, import_profile)
            ],
            "sheet_roles": {name: role for name, role in sheet_roles.items() if role is not None},
            "role_coverage": role_coverage,
            "reference_graph": reference_graph,
            "reference_edge_count": len(reference_graph),
            "technical_rule_count": (
                role_item_counts.get("cel_rule", 0)
                + role_item_counts.get("calculation_rule", 0)
            ),
            "technical_rule_pending_count": (
                role_item_counts.get("cel_rule", 0)
                + role_item_counts.get("calculation_rule", 0)
            ),
            "missing_optional_roles": [
                role
                for role in import_profile.sheet_roles
                if role not in import_profile.required_sheet_roles
                and role_sheet_counts.get(role, 0) == 0
            ],
        }
        return {"summary": summary, "items": items}
    finally:
        workbook.close()
