# 机构工作簿导入配置

资产评估标准工作簿的导入逻辑采用配置驱动。机构更换工作表名称、字段编码列名、状态列或容量限制时，优先调整 OCTOP 的 `config.json`，不应为单个机构修改解析器代码。

## 配置位置

在 OCTOP 的 `config.json` 中增加 `asset_review_workbook` 节点。未配置时使用兼容默认值。

```json
{
  "asset_review_workbook": {
    "sheet_roles": {
      "dictionary": ["数据字典", "字段字典", "Institution Field Catalog"],
      "field_mapping": ["字段映射", "Mapping Register"],
      "report_section_mapping": ["报告章节映射", "Report Section Mapping"]
    },
    "required_sheet_roles": ["dictionary"],
    "metadata_sheet_tokens": ["总览", "说明", "填写样例"],
    "reference_sheet_tokens": ["受控词表"],
    "responsibility_header": "填写责任",
    "field_code_columns": [
      "标准字段编码（Field Code）",
      "标准字段编码",
      "字段编码",
      "Canonical Code"
    ],
    "mapping_target_columns": [
      "目标标准字段编码（Field Code）",
      "目标标准字段编码",
      "目标字段编码",
      "Target Code"
    ],
    "status_column_priority": [
      "专业确认状态",
      "确认状态",
      "核验状态",
      "Professional State"
    ],
    "key_column_tokens": ["id", "编码", "编号", "code", "key"],
    "header_scan_rows": 8,
    "minimum_header_columns": 3,
    "minimum_data_columns": 2,
    "fallback_key_column_count": 2,
    "max_workbook_bytes": 20971520,
    "max_sheets": 80,
    "max_rows_per_sheet": 20000,
    "max_total_items": 50000
  }
}
```

## 配置字段说明

| 配置项 | 作用 |
|---|---|
| `sheet_roles` | 将机构实际工作表名称或别名映射为稳定的业务角色；支持增加自定义角色。未提供时使用兼容默认值；一旦显式提供，该角色表即为完整配置，不会隐式继承旧工作表别名 |
| `required_sheet_roles` | 激活导入解析所必须具备的工作表角色 |
| `metadata_sheet_tokens` | 命中这些名称片段的说明、总览、样例工作表不作为业务数据导入 |
| `reference_sheet_tokens` | 受控词表类工作表的表头识别规则 |
| `responsibility_header` | 标识填写责任行的首列名称 |
| `field_code_columns` | 数据字典中规范字段编码列的候选别名 |
| `mapping_target_columns` | 字段映射中目标规范字段编码列的候选别名 |
| `status_column_priority` | 导入时保留源状态所采用的优先级；不代表自动审核通过 |
| `key_column_tokens` | 用于识别稳定行标识列的名称片段 |
| `header_scan_rows` | 表头扫描范围 |
| `minimum_header_columns` / `minimum_data_columns` | 表头候选及有效表头的最少非空列数 |
| `fallback_key_column_count` | 未识别到稳定键列时，参与临时组合键的前置列数 |
| `max_workbook_bytes` | 工作簿文件大小上限；同时受系统上传上限约束 |
| `max_sheets` / `max_rows_per_sheet` / `max_total_items` | 工作表数量、单表行数及总导入数据量上限 |

## 稳定角色

- `dictionary`：规范字段字典。解析器从配置指定的字段编码列提取 `canonical_field_code`，供模板映射和激活校验使用。
- `field_mapping`：机构字段映射表。解析器使用配置指定的目标字段编码列进行字典引用校验。
- `report_section_mapping`：报告章节映射。报告初稿和章节撰写流程通过角色查询，不依赖具体工作表名称。
- 其他角色：可在 `sheet_roles` 中增加，如专业规则、计算规则、金标准、字段关系等；新增角色无需改变通用 Excel 行解析流程。

角色标识是程序内部稳定契约；机构可以修改角色对应的工作表别名，但不要随意修改已被业务流程引用的角色标识。显式配置 `sheet_roles` 时，应列出该机构实际需要的全部业务角色；未列出的旧工作表名称不会被自动识别为该角色。

## 安全与数据治理约束

1. Excel 内的“已确认”“已审核”等状态只作为 `source_status` 原始信息保存，所有新导入数据仍为 `pending`。
2. 字段映射必须引用字典角色中的规范字段编码；映射 ID 与规范字段编码不可混用。
3. 只有经过人工确认的字典行才可参与激活和模板变量映射。
4. 机构自定义配置必须经过配置校验；非法角色、字段别名类型或容量参数不得静默回退；一个工作表别名同时命中多个角色时，导入应明确报错，不得依赖配置顺序猜测角色。
5. 配置变更不应覆盖历史导入快照；已导入条目保留当时解析出的工作表名称、角色和规范字段编码。
6. 新增机构模板时，先配置角色与字段别名，再用该机构工作簿执行回归测试；不要在解析器中增加机构专属分支。


## 兼容性说明

迁移版本 041 中针对历史记录的旧工作表名称回填，仅用于把迁移前已入库的数据转换为稳定角色；新导入的数据必须由当前机构的 `asset_review_workbook.sheet_roles` 配置解析角色。后续业务查询应使用 `sheet_role`，不得再依赖历史工作表名称。
