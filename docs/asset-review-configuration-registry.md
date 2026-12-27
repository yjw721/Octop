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

## 权限边界

仓储层以配置所有者作为数据范围锚点，API/service 层必须验证操作者是否具有配置管理、测试、审批和发布权限，不能仅凭请求体中的 `owner_user_id` 授权。当前实现已提供配置类型与 Schema 版本注册、动态 JSON Schema、项目绑定权限与审计、回滚新修订版本，以及 SQLite/PostgreSQL 对应迁移；数据库迁移和并发行为仍需通过目标环境自动化测试完成最终验证。

## Schema 注册与发布前校验

`ConfigurationSchemaRegistry` 按 `config_type + schema_version` 注册校验器，并记录独立的 `validator_version`。新增业务类型或 Schema 版本时注册相应校验器即可，不需要修改通用数据库表和生命周期代码。未注册校验器时默认失败关闭；校验器异常或返回格式不符合契约时也会生成失败诊断，不允许进入审批。

每次校验写入 `asset_review_configuration_validation_runs`，保存被校验配置的指纹、校验器版本、结果、诊断、执行人和时间。进入 `pending_approval` 必须存在针对当前配置指纹的最新成功校验记录。失败校验不会被后续状态操作覆盖，重新校验会产生新记录。

## 回滚策略

`ConfigurationService.rollback_to_revision` 不把旧版本状态改回已发布，也不覆盖当前版本，而是读取指定历史版本的内容，创建新的递增版本草稿。新版本必须重新经过测试、审批和发布；因此回滚过程本身也有完整审计记录。

数据库层为配置修订的内容列、配置事件、校验记录和项目绑定快照建立不可变保护。生命周期状态及发布/退役时间可以按状态机更新；配置正文、版本号、指纹和项目历史快照不能通过常规 SQL 更新或删除。SQLite 使用触发器阻止变更，PostgreSQL 使用触发器函数执行同等约束。

## 动态业务 Schema（无代码新增业务类型）

通用校验器内置一个基础元配置类型 `configuration_schema`。管理员可以像其他配置一样创建并发布 Schema 定义：

- `config_type`: `configuration_schema`
- `config_key`: 目标业务配置类型编码
- `schema_version`: Schema 定义自身的版本
- 配置正文：`target_config_type`、`target_schema_version`、`json_schema`

当某个业务配置类型没有专用 Python 校验插件时，服务自动查找同一机构已发布、目标类型和目标 Schema 版本匹配的 JSON Schema。由此新增一个业务类型、字段结构和基础校验约束时，只需新增并发布 Schema 数据，不需要修改通用业务代码。专用校验器仍可用于复杂跨字段、跨文件或专业计算校验。

当前支持的 JSON Schema 子集包括：`type`、`properties`、`required`、`additionalProperties`、`items`、`enum`、字符串长度和正则、数值上下限、数组长度和唯一性。未支持的关键字在 Schema 发布前拒绝，不会静默忽略。

类型与相等性遵循 JSON 数据语义：`integer` 接受数学意义上的整数数值（例如 `1` 和 `1.0`），但不把布尔值当作数字；`enum` 与 `uniqueItems` 将布尔值和数值区分，同时将数值 `1` 与 `1.0` 视为相等。

为降低可配置正则表达式造成拒绝服务的风险，Schema 正则采用受限子集：长度不超过 256 个字符，最多 8 个量词、最多 1 个无界量词，有限重复上限不超过 100；拒绝反向引用、正则扩展语法，以及带重复/分支的量化分组。Schema 发布前执行该检查，运行时也再次执行；现有常见日期格式等有限重复模式仍受支持。


配置 Schema 与待校验 JSON 实例的递归嵌套深度均限制为 64 层，超过限制会产生明确的校验错误，不继续递归。配置修订列表、项目可用配置列表和项目绑定历史列表均支持 `limit` / `offset` 分页；响应包含 `has_more`、`limit` 和 `offset`。项目可用配置查询在数据库层过滤已发布状态及 Schema 元配置类型，避免先加载全部历史版本再在应用层筛选。
专业校验器返回的诊断最多 500 条、序列化后不超过 256 KiB；每条诊断必须为 JSON 对象，包含非空字符串 `code`；`severity` 只能为 `error`、`warning` 或 `info`，未提供时按 `error` 处理。超出数量、大小或格式契约时按校验器契约错误处理并拒绝发布。

API 路径：

- `POST /asset-review/configurations`：创建草稿。
- `GET /asset-review/configurations`：按配置类型、配置键和所有者查询版本。
- `POST /asset-review/configurations/{revision_id}/testing`：进入测试。
- `POST /asset-review/configurations/{revision_id}/validate`：执行已注册校验器或已发布 JSON Schema 校验。
- `POST /asset-review/configurations/{revision_id}/submit`：通过校验后送审。
- `POST /asset-review/configurations/{revision_id}/publish`：发布。
- `POST /asset-review/configurations/{revision_id}/rollback`：从历史版本创建新草稿。
- `POST /asset-review/configurations/{revision_id}/retire`：退役。
- `POST /asset-review/projects/{project_id}/configurations/{revision_id}/bind`：将已发布版本绑定到项目。

配置创建、测试、送审、发布、回滚和退役接口当前限管理员使用；版本列表和详情允许管理员跨机构查看，也允许机构所有者显式查询自己的配置。项目成员可查看本项目所属机构的已发布配置选项和绑定历史；执行绑定要求项目管理权限，并强制配置所有者与项目所有者一致。项目绑定保存独立快照，后续版本发布不改变历史项目。

同一业务类型的不同 `target_schema_version` 可以同时保持已发布状态，以便历史项目继续按其绑定的 Schema 版本验证。相同目标类型和目标 Schema 版本的结构内容一经登记不得替换；结构发生变化必须递增 `target_schema_version`。发布新 Schema 版本不会退役旧 Schema 版本。

配置所有者当前以项目所有者用户标识作为机构数据范围锚点。管理员可代表机构所有者创建配置，但项目绑定在 API 和仓储两层都强制要求配置所有者与项目所有者一致；管理员权限不绕过机构间数据隔离。后续机构实体独立建模时，可将该范围锚点迁移为 institution_id/tenant_id，而不改变配置生命周期和快照模型。

## 项目绑定的验证证据快照

项目绑定要求配置已经发布，并且存在针对当前配置指纹的成功校验记录。绑定时保存对应的 `validation_run_id`。若校验由动态 JSON Schema 执行，还会保存实际使用的 Schema 修订ID、Schema 内容快照及独立指纹；后续发布或退役其他 Schema 版本都不会改变项目既有绑定。若校验由注册的专业插件执行，则绑定仍保存精确校验记录和插件版本标识。

示例（管理员为某机构创建一个新的资产业务类型 Schema 草稿）：

```json
{
  "owner_user_id": 123,
  "config_type": "configuration_schema",
  "config_key": "machinery_equipment",
  "schema_version": 1,
  "configuration": {
    "target_config_type": "machinery_equipment",
    "target_schema_version": 1,
    "json_schema": {
      "type": "object",
      "required": ["equipment_name", "valuation_date"],
      "additionalProperties": false,
      "properties": {
        "equipment_name": {"type": "string", "minLength": 1},
        "valuation_date": {
          "type": "string",
          "pattern": "^20[0-9]{2}-[0-9]{2}-[0-9]{2}$"
        },
        "original_cost": {"type": "number", "minimum": 0}
      }
    }
  }
}
```

发布 Schema 后，创建 `config_type="machinery_equipment"`、`schema_version=1` 的业务配置即可自动使用该结构校验。修改字段结构时递增 `target_schema_version`，旧版本继续保留供历史项目使用。

- `GET /asset-review/projects/{project_id}/configurations/{config_type}/{config_key}`：解析项目当前绑定的最新不可变修订快照。

## 管理界面

资产评估工作台新增管理员“配置中心”面板，可按机构所有者筛选配置版本，创建 JSON 配置草稿，查看配置指纹、校验诊断和版本事件，并执行开始测试、校验、送审、发布、回滚和退役。非管理员调用配置管理 API 时返回 403，前端自动隐藏该管理面板。

- `GET /asset-review/projects/{project_id}/configurations/available`：项目成员查询该项目所属机构可绑定的已发布业务配置。

项目详情页同时提供“项目配置版本绑定”面板：项目成员可查看已发布配置选项和绑定历史；项目负责人或项目管理员可绑定指定版本，查看当前绑定、历史绑定、配置快照、Schema 快照和校验记录。

配置正文用于保存业务元数据、模板结构、字段定义和规则参数，不应直接保存密码、API Key、私钥或其他凭据。需要引用外部服务凭据时，只保存受控的 Secret 标识，由后续企业密钥管理/部署配置提供实际值。

## 工作簿导入资源边界

解析 `.xlsx` 时，先检查 ZIP 容器成员数量（最多 2,048 个）、重复成员路径、加密成员、XLSX 必需目录及解压后总大小（128 MiB）；随后除文件体积、工作表数量、单表行数和总有效数据行数限制外，还会在物化工作表行数据前执行维度检查：单表最多 256 列，`max_row × max_column` 不得超过 250,000 个单元格。超过边界的工作簿直接拒绝，不进入后续解析。该限制用于约束压缩文件展开后的内存占用；机构可调整既有导入配置限额，但不能绕过这两项硬安全边界。配置文件中的可调限额本身也有绝对上限：工作簿 100 MiB、80 个工作表、每表 20,000 行、总计 50,000 条有效数据、表头扫描 64 行；配置值超过上限会在启动配置校验时被拒绝。

配置发布在数据库事务内完成。PostgreSQL 通过锁定配置所有者记录串行化同一所有者的版本创建和发布；SQLite 通过事务写锁串行化写操作。发布新版本时，旧版退役、生命周期事件写入和新版本发布属于同一事务。项目绑定对修订记录加共享锁，避免与并发退役/发布产生不一致快照。竞争发布仍须在目标 PostgreSQL 版本执行并发集成测试后才能验收。
