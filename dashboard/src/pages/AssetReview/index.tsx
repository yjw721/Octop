import { useCallback, useEffect, useState } from "react";
import type { ChangeEvent } from "react";
import {
  AuditOutlined,
  FileOutlined,
  FileSearchOutlined,
  FileTextOutlined,
  FolderOpenOutlined,
  SafetyCertificateOutlined,
} from "@ant-design/icons";
import {
  Button,
  Card,
  Col,
  Empty,
  Form,
  Input,
  Modal,
  Popconfirm,
  Row,
  Select,
  Space,
  Statistic,
  Table,
  Tag,
  Typography,
  message,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { useLocation, useNavigate } from "react-router-dom";
import TemplateManagement from "./TemplateManagement";
import {
  assetReviewApi,
  type AssetReviewProject,
  type AssetReviewProjectWrite,
  assetReviewDocumentApi,
  type AssetReviewDocument,
} from "../../api/modules/assetReview";

const { Title, Paragraph, Text } = Typography;

const sections = [
  { key: "overview", label: "工作台", icon: <FolderOpenOutlined />, path: "/asset-review" },
  { key: "projects", label: "评估项目", icon: <FolderOpenOutlined />, path: "/asset-review/projects" },
  { key: "documents", label: "项目资料", icon: <FileOutlined />, path: "/asset-review/documents" },
  { key: "writing", label: "报告编写", icon: <FileTextOutlined />, path: "/asset-review/writing" },
  { key: "review", label: "报告审核", icon: <AuditOutlined />, path: "/asset-review/review" },
  { key: "rectification", label: "问题整改", icon: <SafetyCertificateOutlined />, path: "/asset-review/rectification" },
  { key: "templates", label: "报告模板", icon: <FileTextOutlined />, path: "/asset-review/templates" },
  { key: "rules", label: "专业规则", icon: <FileSearchOutlined />, path: "/asset-review/rules" },
];

const descriptions: Record<string, string> = {
  documents: "集中管理评估项目的申报资料、权属资料、财务资料及其他工作底稿，支持文档解析与文本提取。",
  writing: "围绕项目资料、报告模板和字段映射开展报告编制。",
  review: "按审核任务、专业规则和报告版本组织审核工作。",
  rectification: "跟踪审核问题、责任分配、修改说明和复核结果。",
  templates: "管理报告模板版本、字段映射、适用范围和发布状态。",
  rules: "维护可版本化的资产评估专业规则与审核规则。",
};

const statusLabels: Record<string, string> = {
  draft: "草稿",
  in_progress: "进行中",
  completed: "已完成",
  archived: "已归档",
};

function formatTimestamp(value: number): string {
  return value ? new Date(value * 1000).toLocaleString() : "—";
}

export default function AssetReviewPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const active = sections.find((item) => item.path === location.pathname)?.key ?? "overview";
  const current = sections.find((item) => item.key === active);
  const [projects, setProjects] = useState<AssetReviewProject[]>([]);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [form] = Form.useForm<AssetReviewProjectWrite>();
  const [documentProjectId, setDocumentProjectId] = useState<string>();
  const [documentType, setDocumentType] = useState("source");
  const [documents, setDocuments] = useState<AssetReviewDocument[]>([]);
  const [documentsLoading, setDocumentsLoading] = useState(false);
  const [documentBusy, setDocumentBusy] = useState<string | null>(null);
  const [previewText, setPreviewText] = useState("");
  const [previewOpen, setPreviewOpen] = useState(false);

  const loadProjects = useCallback(async () => {
    setLoading(true);
    try {
      setProjects(await assetReviewApi.listProjects());
    } catch {
      message.error("评估项目加载失败，请检查登录状态和模块权限");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (active === "projects" || active === "documents") void loadProjects();
  }, [active, loadProjects]);

  useEffect(() => {
    if (active !== "documents" || !documentProjectId) {
      setDocuments([]);
      return;
    }
    let alive = true;
    setDocumentsLoading(true);
    void assetReviewDocumentApi.list(documentProjectId)
      .then((items) => { if (alive) setDocuments(items); })
      .catch(() => { if (alive) message.error("项目资料加载失败"); })
      .finally(() => { if (alive) setDocumentsLoading(false); });
    return () => { alive = false; };
  }, [active, documentProjectId]);

  const createProject = async (values: AssetReviewProjectWrite) => {
    setCreating(true);
    try {
      await assetReviewApi.createProject(values);
      message.success("评估项目创建成功");
      setModalOpen(false);
      form.resetFields();
      await loadProjects();
    } catch {
      message.error("项目创建失败，请检查项目编号是否重复");
    } finally {
      setCreating(false);
    }
  };


  const uploadDocument = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file || !documentProjectId) return;
    setDocumentBusy("upload");
    try {
      await assetReviewDocumentApi.upload(documentProjectId, file, documentType);
      message.success("资料上传成功");
      setDocuments(await assetReviewDocumentApi.list(documentProjectId));
    } catch (error) {
      message.error(error instanceof Error ? error.message : "资料上传失败");
    } finally {
      setDocumentBusy(null);
    }
  };

  const parseDocument = async (record: AssetReviewDocument, ocr = false) => {
    if (!documentProjectId) return;
    setDocumentBusy(record.document_id);
    try {
      const result = await assetReviewDocumentApi.parse(documentProjectId, record.document_id, ocr);
      setPreviewText(result.text_preview);
      setPreviewOpen(true);
      message.success("文档解析完成");
      setDocuments(await assetReviewDocumentApi.list(documentProjectId));
    } catch (error) {
      message.error(error instanceof Error ? error.message : "文档解析失败");
      setDocuments(await assetReviewDocumentApi.list(documentProjectId));
    } finally {
      setDocumentBusy(null);
    }
  };

  const deleteDocument = async (record: AssetReviewDocument) => {
    if (!documentProjectId) return;
    try {
      await assetReviewDocumentApi.delete(documentProjectId, record.document_id);
      message.success("资料已删除");
      setDocuments(await assetReviewDocumentApi.list(documentProjectId));
    } catch {
      message.error("资料删除失败");
    }
  };

  const documentColumns: ColumnsType<AssetReviewDocument> = [
    { title: "资料名称", dataIndex: "document_name", key: "document_name", render: (value: string) => <Text strong>{value}</Text> },
    { title: "类型", dataIndex: "document_type", key: "document_type", render: (value: string) => ({ source: "基础资料", legal: "权属法律资料", financial: "财务资料", asset_inventory: "资产清查资料", valuation_basis: "评估依据", working_paper: "工作底稿", report: "报告文件", other: "其他资料" } as Record<string, string>)[value] || value },
    { title: "大小", dataIndex: "file_size", key: "file_size", render: (value: number) => value < 1024 * 1024 ? (value / 1024).toFixed(1) + " KB" : (value / 1024 / 1024).toFixed(2) + " MB" },
    { title: "解析状态", dataIndex: "parse_status", key: "parse_status", render: (value: string) => <Tag color={value === "completed" ? "success" : value === "failed" ? "error" : value === "processing" ? "processing" : "default"}>{({ pending: "待解析", processing: "解析中", completed: "已完成", failed: "失败" } as Record<string, string>)[value] || value}</Tag> },
    { title: "提取字符", dataIndex: "extracted_char_count", key: "extracted_char_count", render: (value?: number) => value ? value.toLocaleString() : "—" },
    { title: "上传时间", dataIndex: "created_at", key: "created_at", render: formatTimestamp },
    {
      title: "操作",
      key: "actions",
      render: (_, record) => (
        <Space>
          <Button size="small" loading={documentBusy === record.document_id} disabled={documentBusy !== null} onClick={() => void parseDocument(record)}>解析</Button>
          {record.document_name.toLowerCase().endsWith(".pdf") && <Button size="small" disabled={documentBusy !== null} onClick={() => void parseDocument(record, true)}>OCR</Button>}
          <Button size="small" onClick={async () => {
            if (!documentProjectId) return;
            try {
              const blob = await assetReviewDocumentApi.download(documentProjectId, record.document_id);
              const url = URL.createObjectURL(blob);
              const anchor = document.createElement("a");
              anchor.href = url;
              anchor.download = record.document_name;
              anchor.click();
              URL.revokeObjectURL(url);
            } catch { message.error("资料下载失败"); }
          }}>下载</Button>
          {record.parse_status === "completed" && <Button size="small" onClick={async () => {
            if (!documentProjectId) return;
            try {
              const result = await assetReviewDocumentApi.readText(documentProjectId, record.document_id);
              setPreviewText(result.text);
              setPreviewOpen(true);
            } catch { message.error("读取提取文本失败"); }
          }}>查看文本</Button>}
          <Popconfirm title="确定删除该项目资料？" onConfirm={() => void deleteDocument(record)}>
            <Button size="small" danger>删除</Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  const columns: ColumnsType<AssetReviewProject> = [
    {
      title: "项目名称",
      dataIndex: "name",
      key: "name",
      render: (value: string, record) => (
        <Space direction="vertical" size={0}>
          <Text strong>{value}</Text>
          <Text type="secondary" style={{ fontSize: 12 }}>{record.appraised_entity_name || "未填写被评估单位"}</Text>
        </Space>
      ),
    },
    { title: "项目编号", dataIndex: "project_code", key: "project_code", render: (value) => value || "—" },
    { title: "评估类型", dataIndex: "valuation_type", key: "valuation_type", render: (value) => value || "—" },
    {
      title: "项目状态",
      dataIndex: "status",
      key: "status",
      render: (value: string) => <Tag color={value === "in_progress" ? "processing" : "default"}>{statusLabels[value] || value}</Tag>,
    },
    { title: "我的角色", dataIndex: "member_role", key: "member_role" },
    { title: "最近更新", dataIndex: "updated_at", key: "updated_at", render: formatTimestamp },
  ];

  return (
    <div style={{ minHeight: "100%", padding: 24, background: "var(--ant-color-bg-layout, #f5f7fa)" }}>
      <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 16, marginBottom: 20 }}>
        <div>
          <Space align="center">
            <AuditOutlined style={{ fontSize: 24 }} />
            <Title level={3} style={{ margin: 0 }}>资产评估审核</Title>
          </Space>
          <Paragraph type="secondary" style={{ margin: "8px 0 0" }}>
            资产评估报告书写与审核一体化工作台
          </Paragraph>
        </div>
        <Text type="secondary">嵌入式业务应用 · OCTOP</Text>
      </div>

      <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 20 }}>
        {sections.map((item) => (
          <Button
            key={item.key}
            type={active === item.key ? "primary" : "default"}
            icon={item.icon}
            onClick={() => navigate(item.path)}
          >
            {item.label}
          </Button>
        ))}
      </div>

      {active === "overview" ? (
        <>
          <Row gutter={[16, 16]}>
            <Col xs={24} sm={12} xl={6}><Card><Statistic title="进行中项目" value="—" /></Card></Col>
            <Col xs={24} sm={12} xl={6}><Card><Statistic title="待编写报告" value="—" /></Card></Col>
            <Col xs={24} sm={12} xl={6}><Card><Statistic title="待审核任务" value="—" /></Card></Col>
            <Col xs={24} sm={12} xl={6}><Card><Statistic title="待整改问题" value="—" /></Card></Col>
          </Row>
          <Card style={{ marginTop: 16 }}>
            <Title level={5}>业务流程</Title>
            <Paragraph type="secondary" style={{ marginBottom: 0 }}>
              报告编写 → 初稿完善 → 报送审核 → 审核问题修改或答复 → 审核定稿 → 出具报告
            </Paragraph>
          </Card>
        </>
      ) : active === "projects" ? (
        <Card
          title="评估项目"
          extra={<Button type="primary" onClick={() => setModalOpen(true)}>新建项目</Button>}
        >
          <Table
            rowKey="project_id"
            columns={columns}
            dataSource={projects}
            loading={loading}
            pagination={{ pageSize: 10, showSizeChanger: false }}
            locale={{ emptyText: <Empty description="暂无评估项目，点击“新建项目”创建第一个项目" /> }}
            scroll={{ x: 900 }}
          />
        </Card>
      ) : active === "documents" ? (
        <>
          <Card
            title="项目资料管理"
            extra={
              <Space>
                <Select
                  showSearch
                  optionFilterProp="label"
                  placeholder="选择评估项目"
                  style={{ width: 300 }}
                  value={documentProjectId}
                  onChange={setDocumentProjectId}
                  options={projects.map((project) => ({ value: project.project_id, label: (project.project_code ? project.project_code + " · " : "") + project.name }))}
                />
                <Select
                  value={documentType}
                  onChange={setDocumentType}
                  style={{ width: 150 }}
                  options={[
                    { value: "source", label: "基础资料" },
                    { value: "legal", label: "权属法律资料" },
                    { value: "financial", label: "财务资料" },
                    { value: "asset_inventory", label: "资产清查资料" },
                    { value: "valuation_basis", label: "评估依据" },
                    { value: "working_paper", label: "工作底稿" },
                    { value: "report", label: "报告文件" },
                    { value: "other", label: "其他资料" },
                  ]}
                />
                <label>
                  <input
                    type="file"
                    accept=".pdf,.docx,.xlsx,.xls,.csv"
                    disabled={!documentProjectId || documentBusy !== null}
                    onChange={(event) => void uploadDocument(event)}
                    style={{ display: "none" }}
                    id="asset-review-document-upload"
                  />
                  <Button type="primary" disabled={!documentProjectId || documentBusy !== null} loading={documentBusy === "upload"} onClick={() => document.getElementById("asset-review-document-upload")?.click()}>
                    上传资料
                  </Button>
                </label>
              </Space>
            }
          >
            <Paragraph type="secondary">
              支持 PDF、DOCX、XLSX、XLS、CSV。文件存储在 OCTOP 本机持久化目录，上传后可执行文本解析；扫描件 OCR 需在部署环境安装 OCR 扩展。
            </Paragraph>
            <Table
              rowKey="document_id"
              columns={documentColumns}
              dataSource={documents}
              loading={documentsLoading}
              pagination={{ pageSize: 10, showSizeChanger: false }}
              locale={{ emptyText: <Empty description={documentProjectId ? "该项目暂无资料" : "请先选择一个评估项目"} /> }}
              scroll={{ x: 1000 }}
            />
          </Card>
          <Modal title="文档提取文本预览" open={previewOpen} onCancel={() => setPreviewOpen(false)} footer={null} width={900}>
            <Input.TextArea value={previewText} readOnly autoSize={{ minRows: 12, maxRows: 24 }} />
          </Modal>
        </>
      ) : active === "templates" ? (
        <TemplateManagement />
      ) : (
        <Card>
          <Title level={4}>{current?.label}</Title>
          <Paragraph type="secondary">{descriptions[active]}</Paragraph>
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="该业务模块正在建设中" />
        </Card>
      )}

      <Modal
        title="新建评估项目"
        open={modalOpen}
        onCancel={() => setModalOpen(false)}
        onOk={() => form.submit()}
        confirmLoading={creating}
        destroyOnClose
      >
        <Form form={form} layout="vertical" onFinish={createProject}>
          <Form.Item name="name" label="项目名称" rules={[{ required: true, min: 2, max: 200, message: "请输入 2–200 个字符的项目名称" }]}>
            <Input maxLength={200} placeholder="例如：某制造企业股东全部权益价值评估" />
          </Form.Item>
          <Form.Item name="project_code" label="项目编号">
            <Input maxLength={80} placeholder="机构内部项目编号（可选）" />
          </Form.Item>
          <Form.Item name="valuation_purpose" label="评估目的">
            <Input maxLength={200} placeholder="例如：股权转让、资产收购" />
          </Form.Item>
          <Form.Item name="valuation_type" label="评估类型">
            <Input maxLength={120} placeholder="例如：企业价值、单项资产" />
          </Form.Item>
          <Form.Item name="client_name" label="委托人">
            <Input maxLength={200} />
          </Form.Item>
          <Form.Item name="appraised_entity_name" label="被评估单位">
            <Input maxLength={200} />
          </Form.Item>
          <Form.Item name="benchmark_date" label="评估基准日">
            <Input placeholder="YYYY-MM-DD" />
          </Form.Item>
          <Form.Item name="description" label="项目说明">
            <Input.TextArea rows={3} maxLength={4000} />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}
