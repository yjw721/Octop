# 机构前置数据工作簿导入配置

## 目的

工作簿结构识别与具体机构表格布局分离。导入器通过 `WorkbookImportProfile` 读取配置，不应在解析流程中为某家机构或某种评估业务增加专属分支。

机构工作簿 V2.2 的工作表别名是默认初始化配置，不构成系统允许的唯一工作表名称。机构可通过部署配置覆盖角色名称、列别名和资源限制。

## 配置项

| 配置项 | 用途 |
|---|---|
| `sheet_roles` | 工作表业务角色及其名称别名 |
| `required_sheet_roles` | 当前导入场景要求存在的业务角色 |
| `metadata_sheet_tokens` | 需要排除的说明、总览和样例工作表标识 |
| `field_code_columns` | 标准字段编码列别名 |
| `mapping_target_columns` | 映射目标字段编码列别名 |
| `field_name_columns` | 字段名称列别名 |
| `chapter_field_code_columns` | 报告章节引用字段列别名 |
| `role_key_columns` | 各业务角色的单列记录身份及别名 |
| `role_composite_key_columns` | 多列联合身份，如模板 ID + 章节编码、词表类型 + 取值 |
| `reference_columns` | 来源角色、目标角色与引用列的配置 |
| `reference_prefixes` | 混合引用列中各目标角色的 ID 前缀过滤 |
| `status_column_priority` | 源文件状态列的识别优先级（含验收指标“是否通过”） |
| `key_column_tokens` | 未配置角色身份列时使用的通用候选标识 |
| `max_workbook_bytes` | 工作簿原始字节数上限 |
| `max_sheets` | 工作表数量上限 |
| `max_rows_per_sheet` | 单工作表数据行上限 |
| `max_total_items` | 单工作簿总记录上限 |

所有限制值必须为正整数。布尔值、浮点数和数字字符串不视为整数配置。未知业务角色、未知角色身份列配置或错误类型均应在导入前拒绝。

## 记录身份与字段编码

`映射ID` 和标准字段编码具有不同业务含义，不得混用：

- 字典角色以标准字段编码作为字段定义的稳定身份。
- 字段映射角色优先使用“字段映射编码（Mapping Code）”作为映射记录身份，并兼容机构自定义的“映射ID / Mapping ID / Mapping Key”列。
- 映射记录的目标字段编码仍通过 `mapping_target_columns` 引用字典中的标准字段编码。
- 其他角色可通过 `role_key_columns` 为每种角色指定稳定身份列。
- 未配置角色身份列时，才使用通用标识列候选和回退列策略。

重复列名会造成源列覆盖和字段映射歧义，因此导入器按不区分大小写的方式拒绝重复列名，而不是静默覆盖。

## 配置示例

以下示例只展示配置结构。部署时应根据机构实际工作簿填写，不应将示例角色或字段编码当作生产数据。

```yaml
asset_review_workbook:
  sheet_roles:
    dictionary:
      - "Institution Field Catalog"
      - "Field Dictionary"
    field_mapping:
      - "Mapping Register"
  required_sheet_roles:
    - dictionary
  field_code_columns:
    - "Canonical Code"
    - "Field Code"
  mapping_target_columns:
    - "Target Canonical Code"
  role_key_columns:
    dictionary:
      - "Canonical Code"
    field_mapping:
      - "字段映射编码（Mapping Code）"
      - "映射ID"
      - "Mapping ID"
  metadata_sheet_tokens:
    - "Readme"
    - "Examples"
  max_workbook_bytes: 20971520
  max_sheets: 80
  max_rows_per_sheet: 20000
  max_total_items: 50000
```

显式配置 `sheet_roles` 时，该角色表是权威配置，不会自动继承未声明的默认工作表别名。

未提供 `role_key_columns` 时，只会为当前已配置角色保留可适用的默认身份列，不会因为自定义角色集合较小而引入不存在角色的默认配置。

## 导入状态与专业确认

导入结果始终是待审核草稿。源工作簿中的“已确认”等状态仅作为来源信息保留，不会自动变成系统内部的确认状态。字段、映射和规则必须经过授权人员审核后才能进入后续发布流程。

## 版本管理要求

工作簿原始文件摘要、解析配置版本、导入结果和审核状态应在后续配置发布体系中关联保存。修改解析配置不得改写既有导入批次；重新解析应形成新的导入结果，并保留来源文件及配置版本的可追溯关系。

## 导入配置指纹

解析结果摘要同时保存：

- `profile_schema_version`：解析配置结构版本。
- `profile_snapshot`：本次解析使用的完整归一化配置快照。
- `profile_sha256`：对 UTF-8、排序键、紧凑 JSON 序列化结果计算的 SHA-256 指纹。

相同配置产生相同指纹；任一配置项变化都会形成不同指纹。标准包应保留该快照，供后续复核、重新解析和配置发布审计使用。不能只保存部署当前配置，否则配置变更后无法还原历史导入时的解析口径。


## V2.2 跨表引用校验（Profile Schema v3）

导入配置可通过 `reference_columns` 声明“来源业务角色 → 目标业务角色 → 引用列别名”。解析器按稳定记录身份建立目标索引，再对引用值执行精确匹配；多值引用支持英文/中文逗号、分号、顿号、竖线和换行分隔。不得使用显示名称或模糊包含关系代替编码匹配。

默认配置覆盖：
- 字段关系 → 数据字典（目标字段编码）。
- CEL 审核规则 → 数据字典（输入字段编码）、金标准项目（金标准案例 ID）。
- 计算校验规则 → 数据字典（输入字段编码）。
- 审核问题标注、文件样本 → 金标准项目（case_id）。
- 报告章节映射 → CEL 审核规则（章节审核规则 ID）。
- 例外事项 → CEL 审核规则、金标准项目。

找不到目标记录时生成 `unknown_cross_sheet_reference` 错误诊断，并计入 `error_count` 和 `blocking_error_count`。阻断诊断必须修正后重新导入，不得仅靠人工把条目状态改为已确认来绕过。Profile Schema 版本提升为 2；历史导入仍保留原 Schema 版本和原快照。


V2.2 的字段映射主键列为“字段映射编码（Mapping Code）”，它与目标列“目标标准字段编码（Field Code）”是两个不同标识：前者标识一条映射关系，后者指向数据字典中的规范字段。导入器分别保存映射记录身份和目标字段引用，不允许把 Mapping Code 当作 Field Code。


## V2.2 实际工作簿字段约定（Profile Schema v3）

- 项目范围：`scope_id`；数据字典：`标准字段编码（Field Code）`；字段映射：`字段映射编码（Mapping Code）`。
- 字段关系：`关系ID`；CEL：`规则ID`；计算：`计算规则ID`；金标准：`case_id`；问题标注：`annotation_id`。
- 报告章节映射采用复合身份 `(模板ID, 章节编码)`；受控词表采用复合身份 `(词表类型, 取值)`，防止同一模板下多个章节或同一词表多个取值被误判为重复。
- 规范引用列按实际表头识别：字典的 `关联规则ID`、关系的 `源字段编码/字段组` 与 `目标字段编码`、报告章节的 `所需统一字段编码` 与 `章节审核规则ID`、例外的 `关联规则ID`。
- CEL `输入字段编码` 是运行时数据路径（例如 `report.purpose`），不是数据字典 Field Code，不做错误的直接外键校验。
- `关联规则ID` 等混合引用按 `RULE-` / `STD-` 前缀分别校验 CEL 规则与准则规则；规则状态等受控词表按 `(词表类型, 取值)` 建立稳定身份。
- Profile Schema v3 增加复合身份列与引用前缀配置，机构可覆盖别名和引用规则，不需修改解析器源码。


## 复合身份与引用前缀

`role_composite_key_columns` 为需要多列联合唯一的业务角色声明身份组件。V2.2 的报告章节映射使用 `模板ID + 章节编码`，受控词表使用 `词表类型 + 取值`。每个组件可提供多个列别名，但每个组件必须且只能匹配一列。

`reference_prefixes` 用于同一 Excel 列混合引用多个目标角色的情况，例如 `关联规则ID` 同时包含 `RULE-` CEL 规则和 `STD-` 准则规则。只有匹配目标角色前缀的 token 才对该目标角色执行精确引用校验，避免把运行时字段路径（如 `report.purpose`）错误地当作标准字段编码。报告章节的 `所需统一字段编码` 由专用章节字段引用校验器处理。


配置文件采用严格字段白名单；未识别的顶层配置项会直接拒绝，避免字段拼写错误被静默忽略。业务角色、身份列、复合身份列、引用列、引用前缀及资源限制均需通过配置校验。
