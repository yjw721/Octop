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
- 同一文件超过行数、列数、平台 `max_upload_bytes` 文件字节限制或 XLSX 解压后体积限制时会被拒绝；解析器自身也有独立文件字节上限，API 会将平台上传限制显式传入解析器，避免 CSV 绕过统一字节限制。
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

上传接口要求项目负责人或有管理权限的项目管理员。文件大小使用 OCTOP 统一上传限制；原始请求体按 ASGI 数据块增量读取；若 Content-Length 声明值已超过限制则在读取前返回 413，缺失该头或其值未超限时仍以实际流式累计字节数为准，累计超限立即中止并返回 413，不会先将完整超限请求体缓存到应用层内存。解析器再次校验文件字节上限。XLSX 采用只读模式加载，检查 ZIP 解压体积并拒绝宏工程。解析结果作为不可信供应商输入处理，不会执行单元格公式或将其作为程序代码。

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


## 账单差异逐条核查与双向缺失明细

### 多候选匹配详情

账单明细分页接口在存在多候选匹配时，除保留匹配依据中的候选 invocation ID 外，还返回项目范围内可读取的候选调用摘要：
- 调用 ID、供应商请求 ID、模型标识、操作类型；
- 调用状态、调用时间和结束时间；
- Input / Output / Total Token；
- 成本估算状态、成本币种及估算金额。

候选明细仅用于人工判断，不会自动选择候选，也不会因候选成本或 Token 相近而改变匹配结果。前端可从候选详情发起人工复核，确认动作仍要求填写复核理由，并记录不可变审计事件。

### 平台侧未关联调用明细

GET /api/asset-review/projects/{project_id}/unmatched-model-invocations

支持 `model_ref`、`pricing_status`、`created_after`、`created_before`、`limit` 和 `offset` 筛选。默认每页 50 条，最大 200 条。接口仅返回当前项目内尚未关联任何账单明细的模型调用，并提供调用、Token、成本状态等摘要，不返回 Prompt 或模型响应正文。

“未关联调用”不等同于“供应商漏单”：可能是账单尚未导入、账单周期不覆盖、映射未包含该调用，或供应商未提供可用请求标识。平台侧指标按项目统计，不随某个导入批次筛选自动缩小。用户应结合账单来源、账期和导入范围进行人工判断。

### 双向核查口径

- 账单侧：通过导入明细及匹配状态筛选定位 pending、unmatched、ambiguous 记录。
- 平台侧：通过上述接口定位尚未与任何账单行关联的模型调用。
- 两侧结果均为核查线索，不直接构成漏记、漏计费或财务差错结论。


## 项目级账单人工复核任务中心

### 数据与生命周期

Migration 060 新增项目范围的复核任务表及不可变任务事件表，并提供 SQLite / PostgreSQL 双版本迁移。

任务由账单导入行派生，默认针对 ambiguous、unmatched、mismatch 三类行创建。生成操作可按导入批次限制，也可覆盖整个项目；通过 (project_id, line_id) 唯一约束保证重复生成幂等，不重复创建同一账单行任务。

任务状态：
- open：待分配；
- assigned：已分配；
- in_progress：处理中；
- completed：已完成；
- cancelled：已取消。

assigned 和 in_progress 必须有项目成员负责人。completed 只有在账单行已经通过既有人工复核操作变为 matched 或 ignored 后才能设置。已取消任务不能重新打开；已完成任务允许显式重新打开，所有状态和负责人变更均追加事件。

### API

- POST /api/asset-review/projects/{project_id}/billing-review-tasks/generate：项目负责人/管理员生成任务，可选 import_id。
- GET /api/asset-review/projects/{project_id}/billing-review-tasks：项目成员分页查询，支持状态、负责人和导入批次筛选。
- PATCH /api/asset-review/projects/{project_id}/billing-review-tasks/{task_id}：项目负责人/管理员分配或改派；当前负责人或项目负责人可更新任务状态。
- GET /api/asset-review/projects/{project_id}/billing-review-tasks/{task_id}/events：查看不可变操作历史。

负责人必须是当前项目成员且未禁用。所有查询和变更均带项目 ID 约束，任务与账单明细、导入批次关联，不复制原始账单正文。

### 操作顺序

1. 项目负责人生成或补充复核任务。
2. 项目负责人将任务分配给项目成员。
3. 负责人开始处理任务。
4. 从任务进入对应导入批次的账单明细，查看匹配依据及候选调用。
5. 使用既有账单行人工复核功能确认匹配或驳回并填写理由。
6. 账单行变为 matched 或 ignored 后，任务方可标记为 completed。
7. 任务历史保留创建、分配、改派、状态变更的操作人、前后状态及备注。

任务完成状态不代替财务确认、付款审批或会计入账；本模块只记录账单核查和人工匹配决策。


### 任务详情与证据查看

新增 `GET /api/asset-review/projects/{project_id}/billing-review-tasks/{task_id}`，供项目成员查看单条复核任务的完整上下文。响应将任务状态和负责人信息与对应账单行关联，包含：

- 原始账单记录与映射后的标准化记录；
- 字段校验错误、对账差异详情及候选调用 ID；
- 项目范围内实际存在的候选模型调用摘要，包括请求 ID、模型、操作、状态、Token 和成本估算状态；
- 当前账单匹配状态及已关联的模型调用 ID。

候选调用仍按 `project_id` 过滤，且仅返回差异记录中引用并能在当前项目查到的调用，不会自动选择候选。详情视图不返回模型 Prompt、模型响应正文或其他项目的数据。原始账单数据仅对具有项目访问权限的成员开放，后续如需对不同角色实施字段级脱敏，应通过独立的项目数据访问策略配置，而不是在页面写死角色判断。

Dashboard 的任务详情窗口集中展示原始记录、标准化记录、校验错误、差异依据和候选调用，复核人员可据此进入既有账单行人工复核流程。该详情接口只读，不会修改对账结果或任务状态。


### 复核证据附件（Migration 061）

复核任务支持上传文件证据，并通过独立的项目级证据记录保存元数据。附件二进制内容复用 Asset Review 私有文件存储，数据库只保存文件名、媒体类型、字节数、SHA-256、上传人、上传时间、说明和存储键。

API：
- POST /api/asset-review/projects/{project_id}/billing-review-tasks/{task_id}/evidence：上传原始二进制文件。
- GET /api/asset-review/projects/{project_id}/billing-review-tasks/{task_id}/evidence：分页列出证据元数据。
- GET /api/asset-review/projects/{project_id}/billing-review-tasks/{task_id}/evidence/{evidence_id}/download：下载证据并在服务端重新计算 SHA-256。

上传权限：
- 当前任务负责人可以上传自己负责任务的证据。
- 项目负责人和系统管理员可以上传。
- 其他项目成员可以查看和下载，但不能代替负责人上传。
- 所有接口均同时校验 project_id、task_id 和 evidence_id；跨项目资源以 404 隐藏。

完整性与留存：
- 上传大小沿用 OCTOP 的 max_upload_bytes 配置；未配置时沿用平台默认上传限制。
- 文件以独立 ULID 目录保存，复用私有存储目录权限（目录 0700、文件 0600）。
- 下载时重新计算 SHA-256；摘要不一致返回完整性错误，不向用户提供损坏文件。
- 下载使用 application/octet-stream 和 nosniff，避免浏览器将附件作为活动内容内联执行。
- Migration 061 的证据元数据禁止 UPDATE 和 DELETE；应用层没有修改或删除证据接口。
- 数据库事务失败时会清理刚写入的文件，避免产生无元数据的孤立附件。

证据附件是人工复核的支持材料，不代表平台已验证其真实性或专业有效性。上传人仍需填写说明并由复核人员判断证据是否充分。当前存储实现沿用单实例本地文件存储；多实例企业部署前仍需完成共享对象存储适配、备份恢复及保留策略验证。

### 复核意见、答复及证据关联（Migration 062）

复核意见采用追加式记录，不通过更新同一条记录覆盖历史内容。支持三类记录：
- `review`：复核人员提出的复核意见。
- `reply`：针对某条既有意见的答复，必须指定同一任务内的父意见。
- `decision`：项目负责人或管理员形成的最终决定。

新增接口：
- POST /api/asset-review/projects/{project_id}/billing-review-tasks/{task_id}/notes：追加复核意见、答复或最终决定。
- GET /api/asset-review/projects/{project_id}/billing-review-tasks/{task_id}/notes：分页读取完整意见记录及其证据摘要。

权限和约束：
- 任务负责人、项目负责人和系统管理员可以追加复核意见或答复。
- 最终决定仅项目负责人或系统管理员可以追加。
- 任何已存在的意见均不可修改或删除；答复通过 parent_note_id 关联原意见，不覆盖原文。
- evidence_ids 只能引用同一项目、同一复核任务的既有附件；单条意见最多关联 50 个附件，且不允许重复 ID。
- 意见与证据关联在同一事务内创建；关联记录本身同样禁止更新和删除。
- 跨任务父意见、跨项目或不存在的证据均拒绝写入。

意见记录证明的是谁在何时提交了什么内容，以及提交时关联了哪些平台留存附件；它不自动证明意见的专业正确性，也不替代最终账单复核确认操作。

### 批量分配

新增 `POST /api/asset-review/projects/{project_id}/billing-review-tasks/bulk-assign`，项目负责人或管理员可一次分配 1–100 条任务给同一名有效项目成员。请求包含 `task_ids`、`assigned_to` 和可选 `comment`。任务 ID 必须唯一且全部属于当前项目；只要存在不存在、跨项目或已完成/已取消任务，整批操作即失败，不会部分提交。

批量分配在单个数据库事务内执行，并为每条实际变更的任务追加分配事件；待分配任务转为已分配，处理中任务保留处理中状态。重复提交相同负责人时返回未变化数量，不重复写入事件。Dashboard 支持勾选当前页任务、选择负责人并执行批量分配，已完成和已取消任务不可勾选。


### 复核任务时限与 SLA 基础（Migration 063）

Migration 063 为账单复核任务增加可配置时限基础：
- 任务可保存 task_type、sla_policy_id 和 due_at；字段不设置默认任务类型或默认截止时间。
- 项目可配置 SLA 策略，策略按项目内自定义 task_type 区分，时长以正整数秒保存；不预设任务类别、处理时长或提醒阈值。
- 延期申请记录原截止时间、申请截止时间、申请理由、申请人及审批状态；同一任务同一时间只允许一条待审批延期申请。
- 延期事件保留申请、批准或驳回的操作人、前后截止时间、意见和时间戳；事件记录禁止更新和删除。
- 此迁移只建立数据模型，不会自动为既有任务分配 SLA、不自动计算或改变账单复核结论，也不发送外部通知。后续 API/运营面板将负责策略维护、申请审批及逾期派生查询。


### SLA 策略与延期审批 API（Migration 064）

当前已实现的后端接口：
- `GET /api/asset-review/projects/{project_id}/billing-sla-policies`：项目成员读取 SLA 策略。
- `POST /api/asset-review/projects/{project_id}/billing-sla-policies`：项目负责人/管理员创建、更新或停用策略；按项目内 task_type 唯一定位。
- `GET /api/asset-review/projects/{project_id}/billing-sla-policies/{policy_id}/revisions`：读取不可变策略修订历史。
- 生成复核任务时可显式传入 task_type；仅在存在启用策略时计算 due_at = 创建时间 + duration_seconds。未指定 task_type 的既有调用保持无 SLA 行为。
- `GET /api/asset-review/projects/{project_id}/billing-review-tasks/overdue`：按 as_of 时点派生查询逾期任务，不持久化或自动改变任务状态。
- `POST /api/asset-review/projects/{project_id}/billing-review-tasks/{task_id}/extension-requests`：任务负责人或项目负责人申请延期。
- `GET /api/asset-review/projects/{project_id}/billing-task-extension-requests`：项目成员查询延期申请。
- `POST /api/asset-review/projects/{project_id}/billing-task-extension-requests/{request_id}/decision`：项目负责人/管理员批准或驳回。
- `GET /api/asset-review/projects/{project_id}/billing-review-tasks/{task_id}/extension-events`：读取延期事件审计记录。

延期批准时会校验任务截止时间未被并发修改；只有批准才更新任务 due_at。延期申请、审批事件和 SLA 策略修订保留审计记录。停用策略不追溯修改已生成任务的截止时间。逾期仅为派生运营状态，不自动完成、取消或阻断复核任务。

### Dashboard 延期申请、审批与审计操作

账单复核任务中心现已接通延期申请和审批接口：

- 在任务详情中，当前负责人或项目负责人可填写新的本地日期时间及延期理由并提交申请。界面将时间转换为 Unix 秒；新截止时间必须晚于当前时间和任务原截止时间。
- 没有配置 SLA 截止时间的任务不显示可提交状态，不能通过前端绕过后端约束申请延期。
- SLA 卡片提供延期申请列表，可按待审批、已批准、已驳回筛选；列表显示任务、申请人、原截止时间、申请截止时间、理由及审批意见。
- 项目负责人/管理员可对待审批申请执行批准或驳回。两种决定都必须填写审批意见；成功后刷新申请列表、逾期任务及任务队列。
- 任务详情可读取该任务的延期事件历史，展示申请、批准/驳回事件、截止时间变化、操作人、意见及时间。
- 申请与审批均调用既有项目级 API，由后端继续执行任务负责人/项目负责人及项目管理权限校验；前端显示不构成权限依据。
- 延期历史为只读审计记录。批准才会更新任务截止时间；驳回不改变截止时间。界面不自动发送通知，也不自动改变任务状态。

### SLA 运营统计与指标口径

新增项目级只读统计接口：

- `GET /api/asset-review/projects/{project_id}/billing-review-tasks/sla-summary`
- 可选筛选：`assigned_to`、`task_type`、`created_after`、`created_before`、`as_of`。
- 返回整体指标，以及按任务类型、负责人分组的指标；全部统计均限定在当前项目内。
- 任务总数覆盖筛选范围内的全部复核任务；完成率 = 已完成任务数 /（全部任务数 - 已取消任务数），取消任务不作为未完成任务拉低完成率。SLA任务数仅统计设置了 `due_at` 的任务。
- 按时完成率 = 已配置 SLA 且按截止时间完成的任务数 / 已配置 SLA 且已完成的任务数。未配置 SLA 的任务不进入该比率分母；没有已完成 SLA 任务时返回 null，而不是 0%。
- 当前逾期只统计截止时间已过且状态仍为 open、assigned 或 in_progress 的任务；已完成逾期任务单独计入 `completed_late`。
- 平均处理时长按已完成任务的 `completed_at - created_at` 计算；平均已完成逾期时长按 `completed_at - due_at` 计算；当前逾期平均时长按统计时点 `as_of - due_at` 计算。
- 时间范围按任务创建时间过滤，开始和结束时间均包含在内。统计接口只读，不改变任务状态，不触发通知或升级动作。
- Dashboard 提供任务类型、负责人和创建日期筛选，并展示按任务类型、负责人分组的统计结果。

指标不将未配置 SLA 的任务当作按时完成，也不把尚未完成的任务计入按时完成率。


### SLA 自动提醒与逾期升级基础（Migration 065）

Migration 065 新增项目级通知规则、规则不可变修订历史、通知 outbox 和不可变执行事件，支持 SQLite 与 PostgreSQL：

- 规则按项目、任务类型、触发类型和阈值配置。触发类型区分截止前提醒（`before_due`）与逾期后升级（`after_due`）；阈值使用秒保存，不预设提醒提前量、逾期间隔或升级级数。
- 每条规则可独立配置升级级别、接收人策略（当前负责人、项目负责人、项目角色或指定用户）及通知渠道标识。渠道标识只是适配器路由键，不代表已经连接或发送到任何外部服务。
- 规则创建、修改、启用和停用可保留版本快照；修订记录禁止更新和删除。
- Outbox 保存项目、任务、规则、接收人、渠道、载荷、幂等键、重试时间、租约及发送状态。幂等键唯一，避免重复调度产生重复通知。
- 通知执行事件记录排队、领取、送达、失败、重试和进入死信队列等状态，事件禁止更新和删除。
- Outbox 使用租约字段支持多 Worker 竞争领取；仓储层已实现幂等入队、租约领取、成功/失败回写、重试时间和死信状态，领取与发送结果均追加执行事件。 新增独立的 `BillingNotificationWorkerService`、异步 Provider 协议和进程内 Registry；Worker 只领取已注册渠道，采用有界指数退避、发送超时、租约回收和死信状态。
- Worker 领取前会再次核对任务状态和截止时间；任务已完成/取消或截止时间已因延期审批变化时，未发送的旧通知会转为 cancelled 并追加事件，避免发送过期提醒。
- 新增 API：`GET/POST /billing-sla-notification-rules` 配置规则，`GET /billing-sla-notification-rules/{rule_id}/revisions` 查询版本，`POST /billing-sla-notifications/evaluate` 手动扫描并生成待发送记录，`GET /billing-notifications` 查询队列，`GET /billing-notifications/{notification_id}/events` 查询执行历史。写入和手动扫描仅项目负责人/管理员可执行。
- Dashboard 已提供规则新增、编辑、启停、手动扫描、待发送队列和事件历史查看。规则配置需要关联项目中已存在的 SLA 任务类型；指定用户必须是当前项目成员。
- 通知投递 Worker 已接入 `OctopServer` 生命周期，并按配置间隔自动扫描启用规则；必须显式设置 `OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_ENABLED=1` 才会启动，默认关闭。扫描批量、间隔、租约、超时、退避和最大尝试次数均可通过环境变量调整。Provider 必须由启动扩展显式注册；未注册的渠道保持待发送，不会被消费。当前仓库未内置真实外部渠道适配器，凭据管理、发送限流和端到端投递确认仍未完成。投递语义为 at-least-once，Provider 应使用 `notification_id` 或 `dedupe_key` 实现远端幂等。
- 新增 `GET /api/asset-review/projects/{project_id}/billing-notification-delivery-summary`，统计待处理、处理中、送达、可重试失败、死信、取消、终态送达成功率/失败率、平均送达耗时，并按渠道和任务类型分组。Dashboard 已展示上述投递运营指标；统计接口不返回通知载荷和凭据。
- 本迁移只建立持久化结构，不自动生成通知、不发送邮件/短信/企业微信等消息，也不改变任务状态。通知系统失败不得阻断报告生成、报告审核或账单复核流程。

规则的接收人、渠道、触发阈值和升级级别均为项目配置；不得在页面或调度代码中写死机构、角色、渠道和时间阈值。正式启用外部通知前，仍需完成渠道凭据安全存储、发送权限、退订/静默时段、重试上限及失败告警等部署配置。


#### 死信通知人工恢复

- 项目负责人/管理员可通过 `POST /api/asset-review/projects/{project_id}/billing-notifications/{notification_id}/replay` 将死信重新加入队列，必须填写恢复理由。
- 服务端重新检查任务状态和截止时间；任务已完成/取消或截止时间变化时拒绝重放。
- 重放会重置本轮重试计数并立即重新入队，同时为新投递周期轮换 Provider 幂等键；该周期内自动重试继续使用新键。历史投递事件不会删除；新增不可变 `retried` 事件记录操作者、恢复理由、此前尝试次数及新旧幂等键。
- Dashboard 仅对死信行展示“人工重放”，操作前要求填写理由。重复重放和非死信状态重放会被拒绝。
