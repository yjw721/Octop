import { useCallback, useEffect, useRef, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Drawer,
  Empty,
  Form,
  Input,
  Modal,
  Space,
  Select,
  Table,
  Tag,
  Typography,
  message,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { Download, Eye, FileUp, Plus, RefreshCw, Trash2 } from "lucide-react";
import { assetReviewApi } from "../../api/modules/assetReview";
import type {
  AssetReviewDocument,
  AssetReviewFact,
  AssetReviewProject,
  AssetReviewSourceBlock,
} from "../../api/modules/assetReview";
import PageShell from "../../layouts/PageShell";
import { saveBlobAsFile } from "../../utils/saveBlobAsFile";
import StandardPackagesPanel from "./StandardPackagesPanel";
import ReportTemplatesPanel from "./ReportTemplatesPanel";
import ReportsPanel from "./ReportsPanel";

type ProjectForm = {
  name: string;
  project_type: string;
  valuation_subject?: string;
};

type FactForm = {
  field_code: string;
  subject_key?: string;
  period_key?: string;
  value: string;
  unit?: string;
  source_document_id?: string;
  source_locator_json?: string;
};


function parseSourceLocator(raw?: string): Record<string, unknown> {
  if (!raw?.trim()) return {};
  const value: unknown = JSON.parse(raw);
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error("来源定位必须是 JSON 对象");
  }
  return value as Record<string, unknown>;
}

export default function AssetReviewPage() {
  const [projects, setProjects] = useState<AssetReviewProject[]>([]);
  const [selected, setSelected] = useState<AssetReviewProject | null>(null);
  const [facts, setFacts] = useState<AssetReviewFact[]>([]);
  const [documents, setDocuments] = useState<AssetReviewDocument[]>([]);
  const [previewBlocks, setPreviewBlocks] = useState<AssetReviewSourceBlock[]>([]);
  const [previewTitle, setPreviewTitle] = useState("");
  const [previewOpen, setPreviewOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [projectModalOpen, setProjectModalOpen] = useState(false);
  const [factModalOpen, setFactModalOpen] = useState(false);
  const [projectForm] = Form.useForm<ProjectForm>();
  const [factForm] = Form.useForm<FactForm>();
  const uploadInput = useRef<HTMLInputElement>(null);

  const loadProjects = useCallback(async () => {
    setLoading(true);
    try {
      const result = await assetReviewApi.listProjects();
      setProjects(result.items);
      setSelected((current) =>
        current
          ? result.items.find((item) => item.project_id === current.project_id) ?? null
          : null,
      );
    } catch (error) {
      message.error(error instanceof Error ? error.message : "项目列表加载失败");
    } finally {
      setLoading(false);
    }
  }, []);

  const loadFacts = useCallback(async (projectId: string) => {
    try {
      const result = await assetReviewApi.listFacts(projectId);
      setFacts(result.items);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "事实列表加载失败");
    }
  }, []);

  const loadDocuments = useCallback(async (projectId: string) => {
    try {
      const result = await assetReviewApi.listDocuments(projectId);
      setDocuments(result.items);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "资料列表加载失败");
    }
  }, []);

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  useEffect(() => {
    if (selected) {
      void loadFacts(selected.project_id);
      void loadDocuments(selected.project_id);
    } else {
      setFacts([]);
      setDocuments([]);
    }
  }, [selected, loadFacts, loadDocuments]);

  const submitProject = async (values: ProjectForm) => {
    setSaving(true);
    try {
      const result = await assetReviewApi.createProject({
        name: values.name.trim(),
        project_type: values.project_type.trim(),
        valuation_subject: values.valuation_subject?.trim() ?? "",
      });
      setProjectModalOpen(false);
      projectForm.resetFields();
      await loadProjects();
      setSelected(result.project);
      message.success("项目已创建");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "项目创建失败");
    } finally {
      setSaving(false);
    }
  };

  const submitFact = async (values: FactForm) => {
    if (!selected) return;
    setSaving(true);
    try {
      await assetReviewApi.createFact(selected.project_id, {
        field_code: values.field_code.trim(),
        subject_key: values.subject_key?.trim() ?? "",
        period_key: values.period_key?.trim() ?? "",
        value: values.value,
        unit: values.unit?.trim() ?? "",
        source_document_id: values.source_document_id || undefined,
        source_locator: parseSourceLocator(values.source_locator_json),
      });
      setFactModalOpen(false);
      factForm.resetFields();
      await loadFacts(selected.project_id);
      message.success("事实记录已保存，等待专业人员确认");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "事实保存失败");
    } finally {
      setSaving(false);
    }
  };

  const uploadDocument = async (file?: File) => {
    if (!selected || !file) return;
    setUploading(true);
    try {
      await assetReviewApi.uploadDocument(selected.project_id, file);
      await loadDocuments(selected.project_id);
      message.success("项目资料已上传");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "资料上传失败");
    } finally {
      setUploading(false);
      if (uploadInput.current) uploadInput.current.value = "";
    }
  };

  const parseDocument = async (document: AssetReviewDocument) => {
    try {
      await assetReviewApi.parseDocument(document.document_id);
      if (selected) await loadDocuments(selected.project_id);
      message.success("资料解析完成");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "资料解析失败");
    }
  };

  const previewDocument = async (document: AssetReviewDocument) => {
    try {
      const result = await assetReviewApi.getDocumentText(document.document_id);
      setPreviewBlocks(result.items);
      setPreviewTitle(document.filename);
      setPreviewOpen(true);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "资料预览失败");
    }
  };

  const downloadDocument = async (document: AssetReviewDocument) => {
    try {
      const blob = await assetReviewApi.downloadDocument(document.document_id);
      await saveBlobAsFile(blob, document.filename);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "资料下载失败");
    }
  };

  const deleteDocument = async (document: AssetReviewDocument) => {
    try {
      await assetReviewApi.deleteDocument(document.document_id);
      if (selected) await loadDocuments(selected.project_id);
      message.success("资料已删除");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "资料删除失败");
    }
  };

  const reviewFact = async (
    fact: AssetReviewFact,
    decision: "confirmed" | "rejected",
  ) => {
    try {
      await assetReviewApi.reviewFact(
        fact.fact_version_id,
        decision,
        decision === "confirmed" ? "专业人员确认" : "专业人员退回",
      );
      if (selected) await loadFacts(selected.project_id);
      message.success(decision === "confirmed" ? "事实已确认" : "事实已退回");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "审核操作失败");
    }
  };

  const factColumns: ColumnsType<AssetReviewFact> = [
    { title: "字段编码", dataIndex: "field_code", width: 180 },
    { title: "评估对象", dataIndex: "subject_key", width: 150 },
    { title: "期间", dataIndex: "period_key", width: 130 },
    {
      title: "事实值",
      dataIndex: "value",
      render: (value: unknown, row) =>
        `${typeof value === "string" ? value : JSON.stringify(value)}${row.unit ? ` ${row.unit}` : ""}`,
    },
    {
      title: "版本",
      dataIndex: "version",
      width: 80,
      render: (value: number) => `v${value}`,
    },
    {
      title: "状态",
      dataIndex: "status",
      width: 110,
      render: (status: AssetReviewFact["status"]) => (
        <Tag
          color={
            status === "confirmed"
              ? "success"
              : status === "rejected"
                ? "error"
                : "default"
          }
        >
          {status === "confirmed" ? "已确认" : status === "rejected" ? "已退回" : "待确认"}
        </Tag>
      ),
    },
    {
      title: "操作",
      key: "actions",
      width: 180,
      render: (_, fact) =>
        fact.status === "pending" ? (
          <Space>
            <Button size="small" type="primary" onClick={() => void reviewFact(fact, "confirmed")}>
              确认
            </Button>
            <Button size="small" danger onClick={() => void reviewFact(fact, "rejected")}>
              退回
            </Button>
          </Space>
        ) : null,
    },
  ];

  const documentColumns: ColumnsType<AssetReviewDocument> = [
    { title: "文件名", dataIndex: "filename" },
    {
      title: "大小",
      dataIndex: "byte_size",
      width: 100,
      render: (value: number) =>
        value < 1024 * 1024
          ? `${(value / 1024).toFixed(1)} KB`
          : `${(value / 1024 / 1024).toFixed(1)} MB`,
    },
    {
      title: "解析状态",
      dataIndex: "parse_status",
      width: 110,
      render: (status: AssetReviewDocument["parse_status"]) => (
        <Tag color={status === "parsed" ? "success" : status === "failed" ? "error" : "default"}>
          {status === "parsed" ? "已解析" : status === "failed" ? "解析失败" : "待解析"}
        </Tag>
      ),
    },
    {
      title: "片段数",
      dataIndex: "block_count",
      width: 90,
    },
    {
      title: "操作",
      key: "actions",
      width: 250,
      render: (_, document) => (
        <Space>
          <Button size="small" onClick={() => void parseDocument(document)}>
            解析
          </Button>
          <Button
            size="small"
            icon={<Eye size={13} />}
            disabled={document.parse_status !== "parsed"}
            onClick={() => void previewDocument(document)}
          >
            预览
          </Button>
          <Button
            size="small"
            icon={<Download size={13} />}
            onClick={() => void downloadDocument(document)}
          >
            下载
          </Button>
          <Button
            size="small"
            danger
            icon={<Trash2 size={13} />}
            onClick={() => void deleteDocument(document)}
          />
        </Space>
      ),
    },
  ];

  return (
    <PageShell
      title="资产评估"
      subtitle="项目管理、资料解析与项目事实专业确认"
      actions={
        <Space>
          <Button icon={<RefreshCw size={15} />} onClick={() => void loadProjects()}>
            刷新
          </Button>
          <Button type="primary" icon={<Plus size={15} />} onClick={() => setProjectModalOpen(true)}>
            新建项目
          </Button>
        </Space>
      }
    >
      <StandardPackagesPanel />
      {selected ? (
        <>
          <ReportTemplatesPanel
            projectId={selected.project_id}
            businessType={selected.project_type}
            documents={documents}
          />
          <ReportsPanel projectId={selected.project_id} businessType={selected.project_type} />
        </>
      ) : null}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "minmax(260px, 340px) minmax(0, 1fr)",
          gap: 16,
          minHeight: "100%",
        }}
      >
        <Card title="评估项目" loading={loading} bodyStyle={{ padding: 8 }}>
          {projects.length === 0 ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无评估项目" />
          ) : (
            <Space direction="vertical" style={{ width: "100%" }} size={4}>
              {projects.map((project) => (
                <Button
                  key={project.project_id}
                  type={selected?.project_id === project.project_id ? "primary" : "text"}
                  block
                  style={{ height: "auto", textAlign: "left", padding: "10px 12px" }}
                  onClick={() => setSelected(project)}
                >
                  <div>
                    <div>{project.name}</div>
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      {project.project_type}
                    </Typography.Text>
                  </div>
                </Button>
              ))}
            </Space>
          )}
        </Card>
        <Card
          title={selected ? selected.name : "项目工作区"}
          style={{ minWidth: 0 }}
          extra={
            selected ? (
              <Button icon={<Plus size={14} />} onClick={() => setFactModalOpen(true)}>
                新增事实
              </Button>
            ) : null
          }
        >
          {!selected ? (
            <Empty description="请先选择或创建一个评估项目" />
          ) : (
            <>
              <Alert
                type="info"
                showIcon
                style={{ marginBottom: 16 }}
                message="新建事实默认为待确认状态；只有经专业人员确认的事实才能进入报告生成数据。"
              />
              <Typography.Title level={5}>项目事实</Typography.Title>
              <Table
                rowKey="fact_version_id"
                size="small"
                columns={factColumns}
                dataSource={facts}
                pagination={{ pageSize: 8 }}
                scroll={{ x: 900 }}
              />
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  margin: "24px 0 12px",
                }}
              >
                <Typography.Title level={5} style={{ margin: 0 }}>
                  项目资料
                </Typography.Title>
                <Space>
                  <input
                    ref={uploadInput}
                    type="file"
                    accept=".pdf,.docx,.xlsx,.xlsm,.csv,.txt,.md"
                    style={{ display: "none" }}
                    onChange={(event) => void uploadDocument(event.target.files?.[0])}
                  />
                  <Button
                    icon={<FileUp size={14} />}
                    loading={uploading}
                    onClick={() => uploadInput.current?.click()}
                  >
                    上传资料
                  </Button>
                </Space>
              </div>
              <Table
                rowKey="document_id"
                size="small"
                pagination={false}
                dataSource={documents}
                columns={documentColumns}
                scroll={{ x: 760 }}
              />
            </>
          )}
        </Card>
      </div>
      <Modal
        title="新建评估项目"
        open={projectModalOpen}
        onCancel={() => setProjectModalOpen(false)}
        onOk={() => projectForm.submit()}
        confirmLoading={saving}
        destroyOnClose
      >
        <Form form={projectForm} layout="vertical" onFinish={submitProject}>
          <Form.Item name="name" label="项目名称" rules={[{ required: true, whitespace: true }]}>
            <Input maxLength={200} />
          </Form.Item>
          <Form.Item
            name="project_type"
            label="项目类型编码"
            rules={[{ required: true, whitespace: true }]}
          >
            <Input maxLength={100} placeholder="例如 goodwill_impairment" />
          </Form.Item>
          <Form.Item name="valuation_subject" label="评估对象">
            <Input maxLength={500} />
          </Form.Item>
        </Form>
      </Modal>
      <Modal
        title="新增项目事实"
        open={factModalOpen}
        onCancel={() => setFactModalOpen(false)}
        onOk={() => factForm.submit()}
        confirmLoading={saving}
        destroyOnClose
      >
        <Form form={factForm} layout="vertical" onFinish={submitFact}>
          <Form.Item name="field_code" label="字段编码" rules={[{ required: true, whitespace: true }]}>
            <Input maxLength={128} placeholder="使用机构确认的字段编码" />
          </Form.Item>
          <Form.Item name="subject_key" label="对象标识">
            <Input maxLength={256} />
          </Form.Item>
          <Form.Item name="period_key" label="期间">
            <Input maxLength={128} />
          </Form.Item>
          <Form.Item name="value" label="事实值" rules={[{ required: true, whitespace: true }]}>
            <Input.TextArea rows={2} />
          </Form.Item>
          <Form.Item name="unit" label="单位">
            <Input maxLength={64} />
          </Form.Item>
          <Form.Item name="source_document_id" label="来源资料">
            <Select
              allowClear
              showSearch
              optionFilterProp="label"
              placeholder="选择本项目已上传资料（可选）"
              options={documents.map((document) => ({
                value: document.document_id,
                label: document.filename,
              }))}
            />
          </Form.Item>
          <Form.Item name="source_locator_json" label="来源位置（JSON，可选）">
            <Input.TextArea
              rows={2}
              placeholder='例如 {"sheet":"资产组明细","row":8} 或 {"page":3}'
            />
          </Form.Item>
        </Form>
      </Modal>
      <Drawer
        title={previewTitle}
        open={previewOpen}
        onClose={() => setPreviewOpen(false)}
        width={720}
      >
        <Space direction="vertical" style={{ width: "100%" }} size={12}>
          {previewBlocks.map((block, index) => (
            <Card key={index} size="small" title={`片段 ${index + 1} · ${block.block_type}`}>
              <Typography.Paragraph style={{ whiteSpace: "pre-wrap", marginBottom: 8 }}>
                {block.text}
              </Typography.Paragraph>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {JSON.stringify(block.locator)}
              </Typography.Text>
            </Card>
          ))}
        </Space>
      </Drawer>
    </PageShell>
  );
}
