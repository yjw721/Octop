# Asset Review 供应商账单文件导入

## 支持格式

账单导入工作台支持两种文件格式：

- CSV：UTF-8 或 UTF-8 BOM 编码；自动识别逗号、分号、制表符或竖线分隔。
- XLSX：读取单元格计算结果，不执行工作簿宏；仅接受普通 .xlsx 文件。

工作表识别接口仅读取工作簿元数据，不创建导入批次、不写入账单行。当前不接受 XLS、XLSM、ODS、PDF 或压缩包形式的账单。Dashboard 支持一次选择多个 CSV/XLSX 文件，并先在数据库创建持久化批次及逐文件子项，再逐文件独立解析和暂存；单个文件失败不会回滚其他成功文件。批次和子项记录包含处理状态、文件摘要、工作表、导入批次 ID、解析行数、错误原因和尝试次数，刷新页面后仍可查询。多工作表 Excel 在 Dashboard 选择文件后会调用工作表识别接口，返回非空工作表清单；用户可为每个工作簿独立选择工作表，并分别创建导入批次。

## 导入原则

解析器只把首行作为列名，并保留列名原文。解析器不会根据供应商名称猜测字段含义，也不会自动建立字段映射。所有列到标准化字段的关系仍由项目级、版本化的账单字段映射配置负责。

- CSV/XLSX 的空白数据行会被忽略。
- 重复列名、非尾部空列名、无数据行会被拒绝。
- 同一文件超过行数、列数或 XLSX 解压后体积限制时会被拒绝。
- XLSX 有多个非空工作表时必须明确传入 sheet_name，不默认选择第一个工作表。
- 账单行标准化校验仍由 AssetReviewRepo.create_billing_import 执行；错误行保留为隔离记录。
- 文件原始字节计算 SHA-256；导入幂等范围为项目、账单供应商、映射版本、文件摘要和工作表名称。相同工作簿的不同工作表分别形成导入批次；文件名不参与摘要。

## API

POST /api/asset-review/projects/{project_id}/billing-import-batches
GET /api/asset-review/projects/{project_id}/billing-import-batches
GET /api/asset-review/projects/{project_id}/billing-import-batches/{batch_id}
POST /api/asset-review/projects/{project_id}/billing-import-batches/{batch_id}/items/{batch_item_id}/retry
POST /api/asset-review/projects/{project_id}/billing-import-batches/recover-stale
POST /api/asset-review/projects/{project_id}/billing-imports/file

查询参数：

| 参数 | 必填 | 说明 |
|---|---|---|
| mapping_id | 是 | 项目中已配置的账单映射版本 ID |
| filename | 是 | 原始文件名，用于格式识别和审计 |
| sheet_name | 否 | XLSX 工作表名称；多工作表时必须指定 |

请求体为原始文件二进制内容，Content-Type: application/octet-stream。接口复用平台 max_upload_bytes 上传大小限制；解析记录行数上限由导入服务的限制控制。

批量任务创建请求包含 mapping_id 和 items 数组；每个子项包含 source_filename 与 source_sheet_name。文件导入接口在批量场景额外接收 batch_id、batch_item_id，服务端负责更新子项状态及批次汇总状态。失败子项可调用 retry 接口重置为 pending，再使用原文件、原工作表和原 batch/item ID 重新上传；超时 processing 子项可由项目负责人/管理员调用 recover-stale 接口恢复为 pending。恢复接口默认阈值为 15 分钟，允许调整为 60–86400 秒。恢复不会自动重放文件，也不会自动执行对账。成功响应包含 import 批次信息和 parsed_record_count；文件导入不会自动确认财务金额或触发入账。

## Dashboard 操作

1. 先创建或选择正确的账单字段映射版本。
2. 选择 CSV/XLSX 文件。
3. 若 XLSX 含多个非空工作表，为每个工作簿独立选择准确工作表。
4. 上传时系统先创建持久化批量任务，再逐文件处理；可在任务历史中查看文件状态、错误原因和尝试次数。
5. 对失败或恢复后的待处理文件，重新选择原文件并点击对应子项的“重新上传”。
6. 上传成功后检查有效行、错误行和字段标准化结果。
7. 在确认数据质量后，手动执行对账并处理歧义及差异。

## 安全边界

上传接口要求项目负责人或有管理权限的项目管理员。文件大小使用 OCTOP 统一上传限制。XLSX 采用只读模式加载，检查 ZIP 解压体积并拒绝宏工程。解析结果作为不可信供应商输入处理，不会执行单元格公式或将其作为程序代码。

该功能当前不支持将文件直接写入会计系统；账单匹配、人工复核、财务确认和实际入账仍是相互独立的业务状态。


## 映射版本发布前置校验

新建字段映射版本应先保持停用状态。正式导入前，先通过全文件验证接口检查必需字段映射、字段路径、重复账单记录键、时间戳、币种、金额及可选 Token 字段；验证结果按版本和源文件 SHA-256 留存为不可变记录。只有最新一次验证通过的版本才能发布。已发布版本可以停用；需要回滚时，可重新启用此前已验证通过的原版本。具体接口和操作说明见 [账单字段映射预览与生命周期](asset-review-billing-mapping-preview.md)。


## 账单统计与差异分析 API

GET /api/asset-review/projects/{project_id}/billing-analytics

可选筛选参数：provider_key、mapping_id、import_id、model_ref、currency、match_status、created_after、created_before。时间范围采用左闭右开区间；查询受项目成员/管理员权限约束。

响应提供：
- 项目范围内的匹配状态计数，以及按供应商标识、模型引用和币种分组的统计。
- 各币种账单金额、可比较的平台估算成本和金额差额；不同币种始终分组展示，不提供跨币种总额。
- 只有关联调用的成本状态为 estimated、成本金额非空且定价币种与账单币种一致时，才参与金额比较。成本不可用、币种不一致均单独计数，不会把缺失成本按 0 处理。
- Input/Output Token 只有账单与平台两侧数值都存在时才计算差额；缺失值记录为不可比较，不推测。
- 账单侧待匹配/未匹配/多候选记录计数（已隔离的 ignored 行不计入账单金额），以及项目范围内没有任何账单匹配关联的平台调用计数。
- 按对账差异原因归集的计数。

该统计接口为只读分析，不改变账单匹配状态、不自动确认财务金额，也不触发会计入账。平台侧“仅平台调用”计数按项目和调用时间/模型筛选，不受供应商映射或单个导入批次筛选限制；因此不能将它解释为某一供应商账单的最终缺失清单。财务核对仍需结合具体导入批次及人工复核记录。


## 账单 CSV 导出

GET /api/asset-review/projects/{project_id}/billing-imports/{import_id}/export?export_type={raw|normalized|reconciliation}

导出类型：
- raw：原始记录字段，便于留存和回溯。
- normalized：标准化字段、Token、金额及校验错误。
- reconciliation：标准化账单字段、匹配状态、关联调用 ID、差异明细及校验错误。

导出仅针对单个项目内的指定导入批次，遵循项目访问权限。服务端按页读取，默认单次导出上限为 10,000 行；部署配置可通过 `OCTOP_ASSET_REVIEW_MAX_BILLING_EXPORT_ROWS` 环境变量调整为正整数；服务配置对象若提供 `max_billing_export_rows`，则优先使用该值。超过上限返回 413，不会截断后伪装成完整文件。

CSV 使用 UTF-8 BOM 便于常见表格软件识别。文本字段中可能被电子表格解释为公式的内容会进行前置转义；负数金额保留数值形式。导出是只读操作，不会更改导入批次或对账状态。
