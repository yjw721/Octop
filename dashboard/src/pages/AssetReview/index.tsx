import { useCallback, useEffect, useRef, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Drawer,
  Empty,
  Form,
  Input,
  InputNumber,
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
  AssetReviewChapterDraft,
  AssetReviewDocument,
  AssetReviewFact,
  AssetReviewProject,
  AssetReviewReport,
  AssetReviewReportIssue,
  AssetReviewSourceBlock,
} from "../../api/modules/assetReview";
import PageShell from "../../layouts/PageShell";
import { saveBlobAsFile } from "../../utils/saveBlobAsFile";
import ConfigurationRegistryPanel from "./ConfigurationRegistryPanel";
import ProjectConfigurationsPanel from "./ProjectConfigurationsPanel";
import StandardPackagesPanel from "./StandardPackagesPanel";
import ReportTemplatesPanel from "./ReportTemplatesPanel";
import ReportsPanel from "./ReportsPanel";
import ProjectMembersPanel from "./ProjectMembersPanel";
import WorkflowRunsPanel from "./WorkflowRunsPanel";
import ModelUsagePanel from "./ModelUsagePanel";
import ModelCostPanel from "./ModelCostPanel";
import FactProposalsPanel from "./FactProposalsPanel";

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
  currency?: string;
  consolidation_scope?: string;
  source_priority?: number;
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
  const [reviewInbox, setReviewInbox] = useState<AssetReviewReport[]>([]);
  const [reviewInboxLoading, setReviewInboxLoading] = useState(false);
  const [reviewInboxComments, setReviewInboxComments] = useState<Record<string, string>>({});
  const [reviewDetails, setReviewDetails] = useState<AssetReviewReport | null>(null);
  const [reviewDetailIssues, setReviewDetailIssues] = useState<AssetReviewReportIssue[]>([]);
  const [reviewDetailChapters, setReviewDetailChapters] = useState<Record<string, AssetReviewChapterDraft[]>>({});
  const [reviewDetailOpen, setReviewDetailOpen] = useState(false);
  const [reviewIssueModalOpen, setReviewIssueModalOpen] = useState(false);
  const [reviewIssueTitle, setReviewIssueTitle] = useState("");
  const [reviewIssueDescription, setReviewIssueDescription] = useState("");
  const [reviewIssueSeverity, setReviewIssueSeverity] = useState<"low" | "major" | "critical">("major");
  const [reviewIssueSectionCode, setReviewIssueSectionCode] = useState<string>();
  const [reviewIssueSaving, setReviewIssueSaving] = useState(false);
  const [reviewIssueResolutionComments, setReviewIssueResolutionComments] = useState<Record<string, string>>({});
  const [reviewActionLoading, setReviewActionLoading] = useState<string>();
  const [selected, setSelected] = useState<AssetReviewProject | null>(null);
  const [facts, setFacts] = useState<AssetReviewFact[]>([]);
  const [documents, setDocuments] = useState<AssetReviewDocument[]>([]);
  const [previewBlocks, setPreviewBlocks] = useState<AssetReviewSourceBlock[]>([]);
  const [previewTitle, setPreviewTitle] = useState("");
  const [previewOpen, setPreviewOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [parsingDocument, setParsingDocument] = useState<string>();
  const [projectModalOpen, setProjectModalOpen] = useState(false);
  const [factModalOpen, setFactModalOpen] = useState(false);
  const [projectForm] = Form.useForm<ProjectForm>();
  const [factForm] = Form.useForm<FactForm>();
  const uploadInput = useRef<HTMLInputElement>(null);

  const loadReviewInbox = useCallback(async () => {
    setReviewInboxLoading(true);
    try {
      const result = await assetReviewApi.listAssignedReportReviewInbox();
      setReviewInbox(result.items);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "待审核报告加载失败");
    } finally {
      setReviewInboxLoading(false);
    }
  }, []);

  const openReviewDetails = async (report: AssetReviewReport) => {
    try {
      const [detail, issues] = await Promise.all([
        assetReviewApi.getReport(report.report_id),
        assetReviewApi.listReportIssues(report.report_id),
      ]);
      const chapterResults = await Promise.all(
        (detail.report.sections ?? []).map(async (section) => {
          const drafts = await assetReviewApi.listChapterDrafts(
            report.report_id,
            section.section_code,
          );
          return [section.section_code, drafts.items] as const;
        }),
      );
      setReviewDetails(detail.report);
      setReviewDetailIssues(issues.items);
      setReviewDetailChapters(Object.fromEntries(chapterResults));
      setReviewDetailOpen(true);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "报告审核详情加载失败");
    }
  };

  const resolveReviewerIssue = async (issue: AssetReviewReportIssue) => {
    const comment = reviewIssueResolutionComments[issue.issue_id] ?? "";
    if (!comment.trim()) {
      message.warning("确认解决问题时必须填写复核意见。");
      return;
    }
    setReviewIssueSaving(true);
    try {
      await assetReviewApi.updateReportIssue(issue.issue_id, {
        decision: "resolve",
        comment,
      });
      if (reviewDetails) {
        const result = await assetReviewApi.listReportIssues(reviewDetails.report_id);
        setReviewDetailIssues(result.items);
      }
      setReviewIssueResolutionComments((current) => ({ ...current, [issue.issue_id]: "" }));
      message.success("审核问题已确认解决");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "确认问题解决失败");
    } finally {
      setReviewIssueSaving(false);
    }
  };

  const createReviewerIssue = async () => {
    if (!reviewDetails) return;
    if (!reviewIssueTitle.trim() || !reviewIssueDescription.trim()) {
      message.warning("请填写问题标题和问题描述。");
      return;
    }
    setReviewIssueSaving(true);
    try {
      await assetReviewApi.createReportIssue(reviewDetails.report_id, {
        title: reviewIssueTitle.trim(),
        description: reviewIssueDescription.trim(),
        severity: reviewIssueSeverity,
        ...(reviewIssueSectionCode ? { section_code: reviewIssueSectionCode } : {}),
      });
      const result = await assetReviewApi.listReportIssues(reviewDetails.report_id);
      setReviewDetailIssues(result.items);
      setReviewIssueModalOpen(false);
      setReviewIssueTitle("");
      setReviewIssueDescription("");
      setReviewIssueSeverity("major");
      setReviewIssueSectionCode(undefined);
      message.success("审核问题已登记");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "登记审核问题失败");
    } finally {
      setReviewIssueSaving(false);
    }
  };

  const reviewInboxAction = async (
    report: AssetReviewReport,
    decision: "approve" | "request_changes",
  ) => {
    const comment = reviewInboxComments[report.report_id] ?? "";
    if (decision === "request_changes" && !comment.trim()) {
      message.warning("退回整改必须填写审核意见。");
      return;
    }
    setReviewActionLoading(report.report_id);
    try {
      await assetReviewApi.reviewReportSubmission(report.report_id, decision, comment);
      message.success(decision === "approve" ? "报告已审核通过" : "报告已退回整改");
      await loadReviewInbox();
    } catch (error) {
      message.error(error instanceof Error ? error.message : "报告审核操作失败");
    } finally {
      setReviewActionLoading(undefined);
    }
  };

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
    void loadReviewInbox();
  }, [loadProjects, loadReviewInbox]);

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
        currency: values.currency?.trim().toUpperCase() ?? "",
        consolidation_scope: values.consolidation_scope?.trim() ?? "",
        source_priority: values.source_priority ?? 0,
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
    setParsingDocument(document.document_id);
    try {
      const queued = await assetReviewApi.enqueueDocumentParse(
        document.document_id,
      );
      let run = queued.run;
      for (let attempt = 0; attempt < 30; attempt += 1) {
        if (run.status === "succeeded") {
          if (selected) await loadDocuments(selected.project_id);
          message.success("资料后台解析完成");
          return;
        }
        if (run.status === "failed" || run.status === "cancelled") {
          const detail = run.nodes
            .map((node) => node.error_text)
            .filter(Boolean)
            .join("；");
          throw new Error(detail || "资料解析工作流失败");
        }
        await new Promise((resolve) => window.setTimeout(resolve, 2000));
        run = (await assetReviewApi.getWorkflowRun(run.run_id)).run;
      }
      if (selected) await loadDocuments(selected.project_id);
      message.info(
        `资料解析任务已持久化排队，任务编号：${run.run_id}；可在工作流任务中查看进度`,
      );
    } catch (error) {
      if (selected) await loadDocuments(selected.project_id);
      message.error(error instanceof Error ? error.message : "资料解析失败");
    } finally {
      setParsingDocument(undefined);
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
    { title: "币种", dataIndex: "currency", width: 80 },
    { title: "合并口径", dataIndex: "consolidation_scope", width: 110 },
    { title: "来源优先级", dataIndex: "source_priority", width: 100 },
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

  const reviewInboxColumns: ColumnsType<AssetReviewReport> = [
    {
      title: "项目",
      dataIndex: "project_name",
      render: (value: string | undefined, row) => value || row.project_id,
    },
    { title: "报告模板", dataIndex: "template_name" },
    { title: "版本", dataIndex: "version", width: 80, render: (value: number) => "v" + value },
    {
      title: "状态",
      dataIndex: "workflow_status",
      width: 100,
      render: (value: string) => {
        const labels: Record<string, string> = {
          submitted: "已报送",
          in_review: "审核中",
          rectification: "整改中",
          approved: "审核通过",
        };
        return <Tag color={value === "approved" ? "success" : value === "rectification" ? "warning" : "processing"}>{labels[value] ?? value}</Tag>;
      },
    },
    {
      title: "操作",
      width: 390,
      render: (_, row) => (
        <Space wrap>
          <Button size="small" onClick={() => void openReviewDetails(row)}>查看报告</Button>
          <Button
            size="small"
            icon={<Download size={13} />}
            onClick={() => {
              void (async () => {
                try {
                  const blob = await assetReviewApi.downloadReport(row.report_id);
                  await saveBlobAsFile(blob, row.template_code + "-review-v" + row.version + ".docx");
                } catch (error) {
                  message.error(error instanceof Error ? error.message : "报告下载失败");
                }
              })();
            }}
          >
            下载
          </Button>
        </Space>
      ),
    },
    {
      title: "审核意见",
      width: 380,
      render: (_, row) => (
        <Space.Compact style={{ width: "100%" }}>
          <Input
            size="small"
            placeholder="退回整改时必填"
            value={reviewInboxComments[row.report_id] ?? ""}
            onChange={(event) => setReviewInboxComments((current) => ({
              ...current, [row.report_id]: event.target.value,
            }))}
            maxLength={4000}
          />
          <Button
            size="small"
            danger
            loading={reviewActionLoading === row.report_id}
            disabled={row.workflow_status === "rectification"}
            onClick={() => void reviewInboxAction(row, "request_changes")}
          >
            退回
          </Button>
          <Button
            size="small"
            type="primary"
            loading={reviewActionLoading === row.report_id}
            disabled={row.workflow_status === "rectification"}
            onClick={() => void reviewInboxAction(row, "approve")}
          >
            通过
          </Button>
        </Space.Compact>
      ),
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
          <Button
            size="small"
            loading={parsingDocument === document.document_id}
            onClick={() => void parseDocument(document)}
          >
            后台解析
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
      <Card
        title="分配给我的报告审核"
        extra={<Button size="small" icon={<RefreshCw size={14} />} loading={reviewInboxLoading} onClick={() => void loadReviewInbox()}>刷新</Button>}
        style={{ marginBottom: 16 }}
      >
        <Table
          rowKey="report_id"
          size="small"
          loading={reviewInboxLoading}
          columns={reviewInboxColumns}
          dataSource={reviewInbox}
          pagination={{ pageSize: 6 }}
          scroll={{ x: 1100 }}
          locale={{ emptyText: "当前没有分配给你的待审核报告" }}
        />
      </Card>
      <ConfigurationRegistryPanel />
      <StandardPackagesPanel />
      {selected ? (
        <>
          <ProjectConfigurationsPanel
            projectId={selected.project_id}
            canManage={selected.member_role === "project_owner" || selected.member_role === "admin"}
          />
          <ProjectMembersPanel
            projectId={selected.project_id}
            canManage={selected.member_role === "project_owner" || selected.member_role === "admin"}
          />
          <WorkflowRunsPanel
            projectId={selected.project_id}
            canCancel={selected.member_role === "project_owner" || selected.member_role === "admin"}
          />
          <ModelUsagePanel projectId={selected.project_id} />
          <ModelCostPanel projectId={selected.project_id} />
          <ReportTemplatesPanel
            projectId={selected.project_id}
            businessType={selected.project_type}
            documents={documents}
          />
          <ReportsPanel projectId={selected.project_id} businessType={selected.project_type} memberRole={selected.member_role} />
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
            selected && ["project_owner", "preparer", "admin"].includes(selected.member_role ?? "") ? (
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
                {["project_owner", "preparer", "admin"].includes(selected.member_role ?? "") ? (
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
                ) : null}
              </div>
              <Table
                rowKey="document_id"
                size="small"
                pagination={false}
                dataSource={documents}
                columns={documentColumns}
                scroll={{ x: 760 }}
              />
              <FactProposalsPanel
                projectId={selected.project_id}
                documents={documents}
                memberRole={selected.member_role}
              />
            </>
          )}
        </Card>
      </div>
      <Modal
        title="独立审核报告详情"
        open={reviewDetailOpen}
        onCancel={() => setReviewDetailOpen(false)}
        footer={<Button onClick={() => setReviewDetailOpen(false)}>关闭</Button>}
        width={900}
      >
        {reviewDetails ? (
          <Space direction="vertical" style={{ width: "100%" }} size={12}>
            <Space wrap>
              <Typography.Text strong>{reviewDetails.template_name}</Typography.Text>
              <Tag>{reviewDetails.workflow_status}</Tag>
              <Typography.Text type="secondary">版本 v{reviewDetails.version}</Typography.Text>
            </Space>
            {(reviewDetails.sections ?? []).map((section) => (
              <Card key={section.section_id} size="small" title={section.section_name}>
                <Space wrap>
                  <Tag>{section.status === "reviewed" ? "章节已审核" : section.status}</Tag>
                  <Typography.Text type="secondary">必需字段：{section.required_field_codes.join("、") || "未配置"}</Typography.Text>
                </Space>
                {section.missing_field_codes.length ? (
                  <Alert type="warning" showIcon message={"缺失字段：" + section.missing_field_codes.join("、")} style={{ marginTop: 8 }} />
                ) : null}
                {section.ambiguous_field_codes?.length ? (
                  <Alert
                    type="warning"
                    showIcon
                    message={"多范围候选字段，需明确币种/合并口径：" + section.ambiguous_field_codes.join("、")}
                    style={{ marginTop: 8 }}
                  />
                ) : null}
                {(reviewDetailChapters[section.section_code] ?? []).map((draft) => (
                  <Card key={draft.draft_id} size="small" style={{ marginTop: 8 }}>
                    <Space wrap>
                      <Tag color={draft.status === "accepted" ? "success" : draft.status === "rejected" ? "error" : "processing"}>
                        章节版本 v{draft.version} · {draft.status}
                      </Tag>
                      <Typography.Text type="secondary">{draft.model_ref}</Typography.Text>
                    </Space>
                    <Typography.Paragraph style={{ whiteSpace: "pre-wrap", marginTop: 8 }}>
                      {draft.content_markdown}
                    </Typography.Paragraph>
                    {draft.citations.length ? (
                      <Typography.Text type="secondary">
                        事实引用：{draft.citations.map((item) => item.fact_version_id).join("、")}
                      </Typography.Text>
                    ) : null}
                    {draft.missing_data.length ? (
                      <Alert type="warning" showIcon message={"缺失资料：" + draft.missing_data.join("、")} style={{ marginTop: 8 }} />
                    ) : null}
                    {draft.warnings.length ? (
                      <Alert type="warning" showIcon message={draft.warnings.join("；")} style={{ marginTop: 8 }} />
                    ) : null}
                  </Card>
                ))}
              </Card>
            ))}
            <Space style={{ width: "100%", justifyContent: "space-between" }}>
              <Typography.Title level={5} style={{ margin: 0 }}>报告级审核问题</Typography.Title>
              <Button size="small" onClick={() => setReviewIssueModalOpen(true)}>登记问题</Button>
            </Space>
            {reviewDetailIssues.length ? reviewDetailIssues.map((issue) => (
              <Card key={issue.issue_id} size="small" title={issue.title}>
                <Space wrap>
                  <Tag color={issue.severity === "critical" ? "error" : issue.severity === "major" ? "warning" : "default"}>{issue.severity}</Tag>
                  <Tag>{issue.status}</Tag>
                  {issue.section_code ? <Tag>{issue.section_code}</Tag> : null}
                </Space>
                <Typography.Paragraph style={{ marginTop: 6 }}>{issue.description}</Typography.Paragraph>
                {issue.response_text ? <Typography.Text type="secondary">答复：{issue.response_text}</Typography.Text> : null}
                {issue.status === "responded" ? (
                  <Space.Compact style={{ width: "100%", marginTop: 8 }}>
                    <Input
                      placeholder="复核意见（确认解决时必填）"
                      value={reviewIssueResolutionComments[issue.issue_id] ?? ""}
                      onChange={(event) => setReviewIssueResolutionComments((current) => ({
                        ...current, [issue.issue_id]: event.target.value,
                      }))}
                      maxLength={4000}
                    />
                    <Button
                      type="primary"
                      loading={reviewIssueSaving}
                      onClick={() => void resolveReviewerIssue(issue)}
                    >
                      确认解决
                    </Button>
                  </Space.Compact>
                ) : null}
              </Card>
            )) : <Typography.Text type="secondary">没有报告级审核问题。</Typography.Text>}
          </Space>
        ) : null}
      </Modal>
      <Modal
        title="登记报告审核问题"
        open={reviewIssueModalOpen}
        onCancel={() => setReviewIssueModalOpen(false)}
        onOk={() => void createReviewerIssue()}
        confirmLoading={reviewIssueSaving}
        okText="登记问题"
        cancelText="取消"
      >
        <Space direction="vertical" style={{ width: "100%" }} size={10}>
          <Input
            placeholder="问题标题"
            value={reviewIssueTitle}
            onChange={(event) => setReviewIssueTitle(event.target.value)}
            maxLength={300}
          />
          <Input.TextArea
            placeholder="问题描述及整改要求"
            value={reviewIssueDescription}
            onChange={(event) => setReviewIssueDescription(event.target.value)}
            maxLength={10000}
            autoSize={{ minRows: 3, maxRows: 8 }}
          />
          <Select
            style={{ width: "100%" }}
            value={reviewIssueSeverity}
            onChange={(value: "low" | "major" | "critical") => setReviewIssueSeverity(value)}
            options={[
              { value: "low", label: "提示" },
              { value: "major", label: "一般问题" },
              { value: "critical", label: "重大问题" },
            ]}
          />
          <Select
            allowClear
            style={{ width: "100%" }}
            placeholder="关联章节（可选）"
            value={reviewIssueSectionCode}
            onChange={setReviewIssueSectionCode}
            options={(reviewDetails?.sections ?? []).map((section) => ({
              value: section.section_code,
              label: section.ordinal + ". " + section.section_name,
            }))}
          />
        </Space>
      </Modal>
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
          <Form.Item name="unit" label="计量单位">
            <Input maxLength={64} />
          </Form.Item>
          <Form.Item name="currency" label="币种">
            <Input maxLength={8} placeholder="例如 CNY、USD" />
          </Form.Item>
          <Form.Item name="consolidation_scope" label="合并口径">
            <Input maxLength={128} placeholder="例如 合并口径、母公司口径" />
          </Form.Item>
          <Form.Item name="source_priority" label="来源优先级">
            <InputNumber min={0} max={1000} style={{ width: "100%" }} />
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
