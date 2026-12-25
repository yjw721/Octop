# 资产评估项目资料管理与文档解析

## 1. 本阶段范围

本模块为资产评估项目提供独立于 Agent 工作区和 OCTOP 知识库的项目资料管理能力。

- 项目资料上传、列表、下载、删除及分类。
- 原始文件 SHA-256 校验、文件大小、MIME 类型、解析状态和审计日志。
- PDF、DOCX、XLSX、XLS、CSV 的文本提取。
- PDF 扫描件 OCR 采用可选 RapidOCR 适配器。
- 项目资料权限跟随 ar_project_members，不复用 Agent workspace ACL。

## 2. 文件类型与上传协议

允许的扩展名：.pdf、.docx、.xlsx、.xls、.csv。

上传接口采用原始二进制 HTTP Body，不依赖 multipart：

- POST /api/asset-review/v1/projects/{project_id}/documents?document_type=financial
- Content-Type 设置为文件 MIME。
- X-File-Name 设置为 URL 编码后的原始文件名。
- 请求 Body 为文件原始字节。
- 最大文件大小沿用 OCTOP max_upload_mb 配置。

资料分类枚举：

| 值 | 中文含义 |
|---|---|
| source | 基础资料 |
| legal | 权属法律资料 |
| financial | 财务资料 |
| asset_inventory | 资产清查资料 |
| valuation_basis | 评估依据 |
| working_paper | 工作底稿 |
| report | 报告文件 |
| other | 其他资料 |

服务端执行扩展名白名单、MIME 白名单和文件签名/容器结构校验。Office Open XML 文件会检查 ZIP 容器内的必要部件；客户端文件名不会用于生成磁盘路径。

## 3. API 清单

| 方法 | 路径 | 功能 |
|---|---|---|
| GET | /projects/{project_id}/documents | 项目资料列表 |
| POST | /projects/{project_id}/documents | 上传项目资料 |
| GET | /projects/{project_id}/documents/{document_id}/download | 下载原始文件并校验 SHA-256 |
| POST | /projects/{project_id}/documents/{document_id}/parse | 解析文件；JSON 请求体包含 ocr 布尔值 |
| GET | /projects/{project_id}/documents/{document_id}/text | 读取提取文本 |
| DELETE | /projects/{project_id}/documents/{document_id} | 删除资料及提取文本 |

上述接口均受 OCTOP 登录认证和 asset_review 全局权限保护，并进一步检查项目成员关系。

## 4. 项目角色权限

| 项目角色 | 列表/下载/查看文本 | 上传 | 解析/OCR | 删除 |
|---|---:|---:|---:|---:|
| owner | 是 | 是 | 是 | 是 |
| editor | 是 | 是 | 是 | 是 |
| reviewer | 是 | 否 | 否 | 否 |
| viewer | 是 | 否 | 否 | 否 |
| 非项目成员 | 否 | 否 | 否 | 否 |

## 5. 文件存储

默认根目录：

- Linux / Docker：$HOME/.octop/asset-review/documents
- 当前 OCTOP Docker Compose 设置 HOME=/data，并将宿主机 OCTOP 数据目录挂载到 /data/.octop，因此默认文件目录位于持久化挂载卷内。
- 可通过环境变量 OCTOP_ASSET_REVIEW_STORAGE_DIR 覆盖存储根目录。

建议生产环境将该目录纳入独立备份策略。若覆盖环境变量，必须将目标目录映射为 Docker 持久化卷，并限制容器运行用户读写权限。文件存储使用 ULID 生成的不透明 key，POSIX 系统文件权限设置为 0600。

## 6. 文档解析

| 类型 | 引擎 | 提取内容 |
|---|---|---|
| PDF | pypdf | 分页文本 |
| DOCX | python-docx | 段落与表格 |
| XLSX | openpyxl | 工作表与单元格 |
| XLS | xlrd | 工作表与单元格 |
| CSV | Python csv | 行列文本 |

OCR 只针对 PDF 图像页执行；混合型 PDF 中已有文本的页面不会被 OCR 结果覆盖。

启用 OCR 的部署需要安装 OCTOP 完整版镜像或 knowledge-ocr extra（包含 RapidOCR、ONNX Runtime、PyMuPDF）。OCR 依赖未安装时，普通上传和非 OCR 文档解析仍可使用；显式发起 OCR 时会返回明确错误。

## 7. 数据库

迁移文件：

- 034_asset_review_documents.sql（SQLite）
- 034_asset_review_documents.pg.sql（PostgreSQL）

新增字段：

- parsed_at
- page_count
- extracted_char_count
- parse_error

原始资料元数据仍保存在 ar_documents；提取文本以独立文件保存，数据库只记录 extracted_text_key。原始业务文件、提取文本、Agent 会话与知识库文件互相隔离。

## 8. 当前限制与后续工作

- 当前解析为 API 请求内同步执行，适合一期小规模文件处理；大文件批量处理应改为后台任务队列。
- OCR 当前仅覆盖 PDF 图像页；图片附件、TIFF、扫描版 Office 文档后续通过统一 OCR Adapter 扩展。
- 当前没有实现文档内容到报告章节/字段的智能映射；该能力属于后续报告编写阶段。
- 生产部署需验证实际上传大小、OCR 内存占用、磁盘容量、备份恢复及多实例共享存储策略。
