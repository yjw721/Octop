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
