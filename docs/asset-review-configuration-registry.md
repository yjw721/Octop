# 资产评估配置注册中心

## 设计目标

将业务类型、字段字典、字段映射、报告模板、审核规则、计算规则及其他可扩展业务元数据统一纳入版本化配置注册中心。配置类型由数据记录中的 `config_type` 表示，不在数据库结构或状态机中为每一种业务配置类型增加专属列或硬编码分支。

每个配置对象由 `owner_user_id + config_type + config_key` 标识逻辑对象，以递增 `version` 标识不可变修订版本。配置内容必须是 JSON 对象，并保存规范化快照、Schema 版本及 SHA-256 指纹。

## 数据模型

| 数据表 | 职责 |
|---|---|
| `asset_review_configuration_revisions` | 配置对象的修订版本、内容、生命周期状态和指纹 |
| `asset_review_configuration_events` | 配置创建、测试、送审、发布、退役等追加式事件 |
| `asset_review_project_config_bindings` | 项目绑定的配置版本及独立内容快照 |

项目绑定记录不随配置后续发布而更新。新版本发布后，既有项目继续引用原绑定快照；需要升级配置时，应新增绑定记录并保留历史记录。

## 生命周期

```text
draft -> testing -> pending_approval -> published -> retired
             ^             |
             +-------------+
testing -> draft
```

- 创建配置后进入 `draft`。
- 进入 `testing` 后，由测试流程验证配置结构、引用关系和业务约束。
- 测试通过后进入 `pending_approval`。
- 授权审批人发布后进入 `published`。
- 同一机构、配置类型和配置键的新版本发布时，旧的已发布版本自动转为 `retired`。
- 发布版本可主动退役；不允许跳过测试或审批直接发布。
- 回滚不覆盖历史版本：应基于目标历史版本内容创建一个新的修订版本，重新测试、审批和发布。

状态变化在同一数据库事务中更新，并写入追加式事件记录。事件用于审计，不允许通过普通生命周期操作修改或删除。

## 快照与完整性

规范化 JSON 使用 UTF-8、排序键、紧凑分隔符和禁止 NaN/Infinity 的序列化方式计算 SHA-256。读取修订版本、发布修订版本和项目绑定时都要验证指纹。

项目绑定保存配置 Schema 版本、配置内容快照和指纹。即使原配置后续退役，项目历史绑定仍可独立验证和还原。

## 当前仓储接口

- `create_configuration_revision`
- `get_configuration_revision`
- `list_configuration_revisions`
- `list_configuration_events`
- `transition_configuration_revision`
- `bind_project_configuration`
- `get_project_configuration_binding`
- `list_project_configuration_bindings`

所有配置类型均使用同一套接口和生命周期。具体业务配置的 Schema 校验器应在后续服务层按注册的配置类型和 Schema 版本提供，不能把业务字段写死在通用仓储层。

## 权限边界与待完成事项

当前仓储层以配置所有者作为数据范围，调用方仍必须在 API/service 层验证操作者是否具有配置管理、测试、审批和发布权限。不能仅凭请求体中的 `owner_user_id` 授权。

本阶段后续还需补齐：
1. 配置类型与 Schema 版本注册机制。
2. 配置结构、跨配置引用和专业规则校验器。
3. API 层权限检查及测试/审批/发布操作入口。
4. 项目绑定变更的权限与审计。
5. 回滚创建新修订版本的服务接口。
6. SQLite 与 PostgreSQL 的迁移、事务及并发验证。

## Schema 注册与发布前校验

`ConfigurationSchemaRegistry` 按 `config_type + schema_version` 注册校验器，并记录独立的 `validator_version`。新增业务类型或 Schema 版本时注册相应校验器即可，不需要修改通用数据库表和生命周期代码。未注册校验器时默认失败关闭；校验器异常或返回格式不符合契约时也会生成失败诊断，不允许进入审批。

每次校验写入 `asset_review_configuration_validation_runs`，保存被校验配置的指纹、校验器版本、结果、诊断、执行人和时间。进入 `pending_approval` 必须存在针对当前配置指纹的最新成功校验记录。失败校验不会被后续状态操作覆盖，重新校验会产生新记录。

## 回滚策略

`ConfigurationService.rollback_to_revision` 不把旧版本状态改回已发布，也不覆盖当前版本，而是读取指定历史版本的内容，创建新的递增版本草稿。新版本必须重新经过测试、审批和发布；因此回滚过程本身也有完整审计记录。

数据库层为配置修订的内容列、配置事件、校验记录和项目绑定快照建立不可变保护。生命周期状态及发布/退役时间可以按状态机更新；配置正文、版本号、指纹和项目历史快照不能通过常规 SQL 更新或删除。SQLite 使用触发器阻止变更，PostgreSQL 使用触发器函数执行同等约束。
