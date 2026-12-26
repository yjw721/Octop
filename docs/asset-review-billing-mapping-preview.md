# 账单字段映射预览

账单文件导入现在提供非持久化预览接口：

POST /api/asset-review/projects/{project_id}/billing-imports/file/preview

查询参数 mapping_id、filename 必填；sheet_name 仅在选择 Excel 工作表时提供；sample_limit 控制返回样本数，范围为 1–50。

请求体为原始 CSV/XLSX 文件二进制。接口使用已保存且启用的项目字段映射版本解析文件，返回：
- 解析到的总记录数；
- 映射版本及账单供应商标识；
- 必需标准字段中尚未配置映射的字段；
- 最多 sample_limit 条样本的标准化字段值；
- 样本中必需字段缺失值。

预览不会创建账单导入批次，不写入数据库，也不触发自动对账。预览只用于检查字段路径与样本数据是否符合预期，不能代替正式导入时的逐行完整校验。样本通过也不代表整个文件所有行都有效。

Dashboard 的操作顺序为：选择映射版本和文件 → 预览字段映射 → 检查必需字段及样本值 → 上传并暂存 → 检查正式导入行的校验结果 → 手动执行对账。


## 字段映射版本生命周期审计

Migration 057 新增 `asset_review_billing_mapping_events`，记录映射版本创建、启用和停用事件。事件与映射状态变更在同一数据库事务内写入，避免状态已变更但审计事件缺失。

- 映射版本的字段路径和模型供应商标识保持不可变；修改配置必须创建新的 mapping_version。
- 对已有版本重复保存相同配置不会重复产生事件。
- 只有启用状态实际发生变化时，才追加 enabled 或 disabled 事件。
- 已创建的映射事件不提供更新或删除接口；SQLite 和 PostgreSQL 均通过数据库触发器拒绝直接更新或删除审计事件。映射配置被账单导入批次引用时保留原版本。
- 项目成员可读取其有权访问的映射生命周期事件；映射配置写入仍要求项目负责人或管理员。

审计查询接口：

`GET /api/asset-review/projects/{project_id}/billing-mapping-profiles/{mapping_id}/events?limit=50&offset=0`

返回事件类型、变更前后启用状态、操作人和时间，支持分页。Dashboard 在已启用映射版本列表中提供“查看历史”入口。


## 全文件验证与发布

Migration 058 新增不可变的 `asset_review_billing_mapping_validations` 验证记录表。映射版本创建时默认保持停用；API 不允许通过保存接口直接启用新版本。

操作顺序：

1. 创建映射版本（草稿/停用状态）。
2. 上传 CSV/XLSX 样本文件，调用全文件验证接口。
3. 验证器遍历文件全部记录，检查必需字段映射、字段路径取值、记录键重复、时间戳、币种、金额和可选 Token 数值。
4. 验证结果以不可变记录保存，包含源文件 SHA-256、记录总数、有效/无效数量和受限数量的问题样本。
5. 只有最新一次验证状态为 `passed` 的停用版本可以发布；发布与生命周期事件在同一事务中完成。
6. 已发布映射版本不允许重新验证或修改。配置调整必须创建新的 `mapping_version`。

接口：

- `POST /api/asset-review/projects/{project_id}/billing-mapping-profiles/{mapping_id}/validate?filename=...`：请求体为 CSV/XLSX 二进制，验证所有行，不创建账单导入批次。
- `GET /api/asset-review/projects/{project_id}/billing-mapping-profiles/{mapping_id}/validations`：分页查询验证历史。
- `POST /api/asset-review/projects/{project_id}/billing-mapping-profiles/{mapping_id}/publish`：仅允许最新验证通过的版本发布。

验证记录在 SQLite 与 PostgreSQL 中均通过数据库触发器禁止更新和删除。验证与发布对映射行加锁串行化，避免验证结果与发布状态并发竞争。验证通过仅表示映射规则与该次样本文件的数据质量检查通过，不代表供应商账单金额已与平台调用完成财务核对。


### 停用与回滚

- `POST /api/asset-review/projects/{project_id}/billing-mapping-profiles/{mapping_id}/disable`：项目负责人/管理员停用当前版本，追加不可变 `disabled` 事件。
- 已发布版本停用后，原验证记录保留。若需要恢复该版本，可在最新验证记录仍为 `passed` 时调用发布接口重新启用，追加新的 `enabled` 事件。
- 如果映射规则需要变化，不应复用旧版本号或覆盖配置；应创建新版本、重新执行全文件验证，再发布。
- 停用映射不会删除历史导入批次、账单明细或对账审计事件；已存在批次仍保留其原 mapping_id 和 mapping_version。
