import { useCallback, useEffect, useMemo, useState } from "react";
import { Alert, Button, Card, Descriptions, Input, Modal, Popconfirm, Select, Space, Table, Tag, Typography, message } from "antd";
import type { ColumnsType } from "antd/es/table";
import { Download, FileOutput, RefreshCw } from "lucide-react";
import {
  assetReviewApi,
  type AssetReviewChapterDraft,
  type AssetReviewChapterProvenance,
  type AssetReviewReport,
  type AssetReviewReportIssue,
  type AssetReviewReportWorkflowEvent,
  type AssetReviewReportSection,
  type AssetReviewReportTemplate,
  type AssetReviewProjectMember,
} from "../../api/modules/assetReview";
import { saveBlobAsFile } from "../../utils/saveBlobAsFile";
import WorkflowTaskPanel from "./WorkflowTaskPanel";

type Props = { projectId: string; businessType: string; memberRole?: string };

export default function ReportsPanel({ projectId, businessType, memberRole }: Props) {
  const [templates, setTemplates] = useState<AssetReviewReportTemplate[]>([]);
  const [reports, setReports] = useState<AssetReviewReport[]>([]);
  const [projectMembers, setProjectMembers] = useState<AssetReviewProjectMember[]>([]);
  const [templateId, setTemplateId] = useState<string>();
  const [subjectKey, setSubjectKey] = useState("");
  const [periodKey, setPeriodKey] = useState("");
  const [currency, setCurrency] = useState("");
  const [consolidationScope, setConsolidationScope] = useState("");
  const [loading, setLoading] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [reportDetails, setReportDetails] = useState<Record<string, AssetReviewReport>>({});
  const [workflowEvents, setWorkflowEvents] = useState<Record<string, AssetReviewReportWorkflowEvent[]>>({});
  const [reportIssues, setReportIssues] = useState<Record<string, AssetReviewReportIssue[]>>({});
  const [reviewerInputs, setReviewerInputs] = useState<Record<string, string>>({});
  const [handoverComments, setHandoverComments] = useState<Record<string, string>>({});
  const [workflowComments, setWorkflowComments] = useState<Record<string, string>>({});
  const [transitioningReport, setTransitioningReport] = useState<string>();
  const [issueModalReport, setIssueModalReport] = useState<AssetReviewReport>();
  const [issueTitle, setIssueTitle] = useState("");
  const [issueDescription, setIssueDescription] = useState("");
  const [issueSeverity, setIssueSeverity] = useState<"low" | "major" | "critical">("major");
  const [issueSectionCode, setIssueSectionCode] = useState<string>();
  const [issueResponses, setIssueResponses] = useState<Record<string, string>>({});
  const [savingIssue, setSavingIssue] = useState<string>();
  const [chapterDrafts, setChapterDrafts] = useState<Record<string, AssetReviewChapterDraft[]>>({});
  const [generatingChapter, setGeneratingChapter] = useState<string>();
  const [queueingChapter, setQueueingChapter] = useState<string>();
  const [editingDraft, setEditingDraft] = useState<AssetReviewChapterDraft>();
  const [editContent, setEditContent] = useState("");
  const [savingEdit, setSavingEdit] = useState(false);
  const [reviewingDraft, setReviewingDraft] = useState<string>();
  const [reviewComments, setReviewComments] = useState<Record<string, string>>({});
  const [provenanceDraft, setProvenanceDraft] = useState<AssetReviewChapterDraft>();
  const [provenance, setProvenance] = useState<AssetReviewChapterProvenance>();
  const [loadingProvenance, setLoadingProvenance] = useState(false);
  const [versionCompare, setVersionCompare] = useState<{
    older: AssetReviewChapterDraft;
    newer: AssetReviewChapterDraft;
  }>();

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [templateResult, reportResult, memberResult] = await Promise.all([
        assetReviewApi.listReportTemplates(projectId),
        assetReviewApi.listReports(projectId),
        assetReviewApi.listProjectMembers(projectId),
      ]);
      const available = templateResult.items.filter(
        (item) => item.status === "published" && item.business_type === businessType,
      );
      setTemplates(available);
      setTemplateId((current) => current && available.some((item) => item.template_id === current)
        ? current : available[0]?.template_id);
      setReports(reportResult.items);
      setProjectMembers(memberResult.items);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "报告草稿列表加载失败");
    } finally {
      setLoading(false);
    }
  }, [projectId, businessType]);

  useEffect(() => { void load(); }, [load]);

  const generate = async () => {
    if (!templateId) return;
    setGenerating(true);
    try {
      const result = await assetReviewApi.generateReportDraft(projectId, {
        template_id: templateId,
        ...(subjectKey.trim() ? { subject_key: subjectKey.trim() } : {}),
        ...(periodKey.trim() ? { period_key: periodKey.trim() } : {}),
        ...(currency.trim() ? { currency: currency.trim().toUpperCase() } : {}),
        ...(consolidationScope.trim()
          ? { consolidation_scope: consolidationScope.trim() }
          : {}),
      });
      message.success("报告初稿文件已生成");
      setReports((current) => [result.report, ...current]);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "报告初稿生成失败");
    } finally {
      setGenerating(false);
    }
  };

  const chapterKey = (reportId: string, sectionCode: string) => `${reportId}:${sectionCode}`;

  const loadReportDetails = async (report: AssetReviewReport) => {
    try {
      const [result, eventResult, issueResult] = await Promise.all([
        assetReviewApi.getReport(report.report_id),
        assetReviewApi.listReportWorkflowEvents(report.report_id),
        assetReviewApi.listReportIssues(report.report_id),
      ]);
      setReportDetails((current) => ({ ...current, [report.report_id]: result.report }));
      setWorkflowEvents((current) => ({ ...current, [report.report_id]: eventResult.items }));
      setReportIssues((current) => ({ ...current, [report.report_id]: issueResult.items }));
      await Promise.all((result.report.sections ?? []).map(async (section) => {
        const drafts = await assetReviewApi.listChapterDrafts(report.report_id, section.section_code);
        setChapterDrafts((current) => ({
          ...current,
          [chapterKey(report.report_id, section.section_code)]: drafts.items,
        }));
      }));
    } catch (error) {
      message.error(error instanceof Error ? error.message : "章节草稿加载失败");
    }
  };

  const generateChapter = async (report: AssetReviewReport, section: AssetReviewReportSection) => {
    const key = chapterKey(report.report_id, section.section_code);
    setGeneratingChapter(key);
    try {
      const result = await assetReviewApi.generateChapterDraft(report.report_id, section.section_code);
      setChapterDrafts((current) => ({
        ...current,
        [key]: [result.draft, ...(current[key] ?? [])],
      }));
      message.success(`章节“${section.section_name}”已生成待审草稿`);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "AI章节生成失败");
    } finally {
      setGeneratingChapter(undefined);
    }
  };

  const enqueueChapter = async (report: AssetReviewReport, section: AssetReviewReportSection) => {
    const key = chapterKey(report.report_id, section.section_code);
    setQueueingChapter(key);
    try {
      const idempotencyKey = globalThis.crypto?.randomUUID?.()
        ?? `chapter-${report.report_id}-${section.section_code}-${Date.now()}`;
      const result = await assetReviewApi.enqueueChapterGeneration(
        report.report_id,
        section.section_code,
        idempotencyKey,
      );
      message.success(
        result.queued
          ? `章节“${section.section_name}”已加入后台任务队列`
          : `已存在对应任务，当前状态：${result.run.status}`,
      );
    } catch (error) {
      message.error(error instanceof Error ? error.message : "提交后台章节生成任务失败");
    } finally {
      setQueueingChapter(undefined);
    }
  };

  const openProvenance = async (draft: AssetReviewChapterDraft) => {
    setProvenanceDraft(draft);
    setProvenance(undefined);
    setLoadingProvenance(true);
    try {
      const result = await assetReviewApi.getChapterDraftProvenance(draft.draft_id);
      setProvenance(result.provenance);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "章节证据追溯加载失败");
    } finally {
      setLoadingProvenance(false);
    }
  };

  const closeProvenance = () => {
    setProvenanceDraft(undefined);
    setProvenance(undefined);
  };

  const openEditor = (draft: AssetReviewChapterDraft) => {
    setEditingDraft(draft);
    setEditContent(draft.content_markdown);
  };

  const compareLatestChapterVersions = (drafts: AssetReviewChapterDraft[]) => {
    if (drafts.length < 2) return;
    setVersionCompare({ older: drafts[1], newer: drafts[0] });
  };

  const saveRevision = async () => {
    if (!editingDraft || !editContent.trim()) return;
    setSavingEdit(true);
    try {
      const result = await assetReviewApi.reviseChapterDraft(editingDraft.draft_id, {
        content_markdown: editContent,
        reason: "评估人员人工完善章节内容",
      });
      const key = chapterKey(editingDraft.report_id, editingDraft.section_code);
      setChapterDrafts((current) => ({
        ...current,
        [key]: [result.draft, ...(current[key] ?? [])],
      }));
      setEditingDraft(undefined);
      message.success("人工修改已保存为新版本，原版本保留");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "章节修改保存失败");
    } finally {
      setSavingEdit(false);
    }
  };

  const reviewDraft = async (draft: AssetReviewChapterDraft, decision: "accepted" | "rejected") => {
    setReviewingDraft(draft.draft_id);
    try {
      const comment = reviewComments[draft.draft_id] ?? "";
      if (decision === "accepted" && (draft.missing_data.length || draft.warnings.length) && !comment.trim()) {
        message.warning("本章节存在缺失资料或警示，请填写审核意见后再接受。");
        return;
      }
      const result = await assetReviewApi.reviewChapterDraft(draft.draft_id, decision, comment);
      const key = chapterKey(draft.report_id, draft.section_code);
      setChapterDrafts((current) => ({
        ...current,
        [key]: (current[key] ?? []).map((item) =>
          item.draft_id === result.draft.draft_id ? result.draft : item,
        ),
      }));
      message.success(decision === "accepted" ? "章节已审核确认" : "章节已退回");
      const report = reports.find((item) => item.report_id === draft.report_id);
      if (report) await loadReportDetails(report);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "章节审核操作失败");
    } finally {
      setReviewingDraft(undefined);
    }
  };

  const submitReportIssue = async () => {
    if (!issueModalReport) return;
    if (!issueTitle.trim() || !issueDescription.trim()) {
      message.warning("请填写问题标题和问题描述。");
      return;
    }
    setSavingIssue(issueModalReport.report_id);
    try {
      await assetReviewApi.createReportIssue(issueModalReport.report_id, {
        title: issueTitle.trim(),
        description: issueDescription.trim(),
        severity: issueSeverity,
        ...(issueSectionCode ? { section_code: issueSectionCode } : {}),
      });
      message.success("审核问题已登记");
      setIssueModalReport(undefined);
      setIssueTitle("");
      setIssueDescription("");
      setIssueSeverity("major");
      setIssueSectionCode(undefined);
      await loadReportDetails(issueModalReport);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "审核问题登记失败");
    } finally {
      setSavingIssue(undefined);
    }
  };

  const updateReportIssue = async (report: AssetReviewReport, issue: AssetReviewReportIssue) => {
    const comment = issueResponses[issue.issue_id] ?? "";
    if (!comment.trim()) {
      message.warning(issue.status === "open" ? "请填写整改答复。" : "请填写问题解决意见。");
      return;
    }
    setSavingIssue(issue.issue_id);
    try {
      await assetReviewApi.updateReportIssue(
        issue.issue_id,
        issue.status === "open"
          ? { decision: "respond", response_text: comment }
          : { decision: "resolve", comment },
      );
      setIssueResponses((current) => ({ ...current, [issue.issue_id]: "" }));
      message.success(issue.status === "open" ? "整改答复已提交" : "问题已解决");
      await loadReportDetails(report);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "问题状态更新失败");
    } finally {
      setSavingIssue(undefined);
    }
  };

  const download = useCallback(async (report: AssetReviewReport) => {
    try {
      const blob = await assetReviewApi.downloadReport(report.report_id);
      saveBlobAsFile(blob, `${report.template_code}-draft-v${report.version}.docx`);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "报告文件下载失败");
    }
  }, []);

  const columns: ColumnsType<AssetReviewReport> = useMemo(() => [
    { title: "报告模板", dataIndex: "template_name" },
    { title: "版本", dataIndex: "version", width: 80, render: (value: number) => `v${value}` },
    { title: "币种", dataIndex: "currency", width: 80 },
    { title: "合并口径", dataIndex: "consolidation_scope", width: 120 },
    {
      title: "快照状态",
      dataIndex: "is_stale",
      width: 100,
      render: (value: boolean) =>
        value ? <Tag color="warning">已过期</Tag> : <Tag color="success">有效</Tag>,
    },
    { title: "已确认事实", dataIndex: ["generation_summary", "confirmed_fact_count"], width: 110 },
    {
      title: "变量填充",
      width: 150,
      render: (_, row) => `${row.generation_summary.resolved_variable_count}/${row.generation_summary.variable_count}`,
    },
    {
      title: "待补充变量",
      width: 110,
      render: (_, row) => row.generation_summary.unresolved_variables.length,
    },
    {
      title: "章节",
      width: 100,
      render: (_, row) => `${row.generation_summary.sections_pending_content} 章待写`,
    },
    {
      title: "流程状态",
      dataIndex: "workflow_status",
      width: 110,
      render: (value: string) => {
        const labels: Record<string, string> = {
          drafting: "编写中",
          submitted: "已报送",
          in_review: "审核中",
          rectification: "整改中",
          approved: "审核通过",
          finalized: "已定稿",
        };
        return <Tag color={value === "finalized" ? "success" : value === "rectification" ? "warning" : "processing"}>{labels[value] ?? value}</Tag>;
      },
    },
    {
      title: "操作",
      width: 100,
      render: (_, row) => <Button size="small" icon={<Download size={14} />} onClick={() => void download(row)}>下载 DOCX</Button>,
    },
  ], [download]);

  return (
    <>
      <WorkflowTaskPanel projectId={projectId} />
      <Card
      title="报告初稿"
      extra={<Button size="small" icon={<RefreshCw size={14} />} onClick={() => void load()}>刷新</Button>}
      style={{ marginBottom: 16 }}
    >
      <Space wrap style={{ marginBottom: 12 }}>
        <Select
          style={{ minWidth: 260 }}
          placeholder="选择已发布报告模板"
          value={templateId}
          onChange={setTemplateId}
          options={templates.map((item) => ({ value: item.template_id, label: `${item.name} · ${item.template_code} v${item.version}` }))}
        />
        <Input style={{ width: 180 }} placeholder="对象标识（可选）" value={subjectKey} onChange={(event) => setSubjectKey(event.target.value)} />
        <Input style={{ width: 160 }} placeholder="评估期间（可选）" value={periodKey} onChange={(event) => setPeriodKey(event.target.value)} />
        <Input
          style={{ width: 120 }}
          placeholder="币种（如 CNY）"
          maxLength={8}
          value={currency}
          onChange={(event) => setCurrency(event.target.value)}
        />
        <Input
          style={{ width: 170 }}
          placeholder="合并口径（可选）"
          maxLength={128}
          value={consolidationScope}
          onChange={(event) => setConsolidationScope(event.target.value)}
        />
        <Button type="primary" icon={<FileOutput size={14} />} loading={generating} disabled={!templateId} onClick={() => void generate()}>生成报告初稿</Button>
      </Space>
      <Alert
        type="info"
        showIcon
        message="报告初稿先填充模板变量；展开报告后可逐章调用本地模型生成待审草稿。远程模型不会自动调用，AI内容及事实引用均需专业人员核验。"
        style={{ marginBottom: 12 }}
      />
      <Table
        rowKey="report_id"
        size="small"
        loading={loading}
        columns={columns}
        dataSource={reports}
        pagination={{ pageSize: 8 }}
        onExpand={(expanded, row) => { if (expanded) void loadReportDetails(row); }}
        expandedRowRender={(row) => {
          const detail = reportDetails[row.report_id];
          if (!detail) return <Typography.Text type="secondary">正在加载章节信息…</Typography.Text>;
          const canEditReport = ["drafting", "rectification"].includes(detail.workflow_status);
          const canPrepareReport = canEditReport && ["project_owner", "preparer"].includes(memberRole ?? "");
          const canReviewChapter = canEditReport && ["project_owner", "professional_reviewer"].includes(memberRole ?? "");
          const canCreateIssues = ["professional_reviewer", "independent_reviewer"].includes(memberRole ?? "");
          const canManageReviewAssignment = memberRole === "project_owner";
          const reviewerOptions = projectMembers
            .filter((member) => member.role === "independent_reviewer" && !member.disabled)
            .map((member) => ({
              value: String(member.user_id),
              label: `${member.display_name || member.username || `用户 ${member.user_id}`}（${member.username || member.user_id}）`,
            }));
          const reviewerIdValue = reviewerInputs[row.report_id] ?? String(detail.reviewer_user_id ?? "");
          const statusLabels: Record<string, string> = {
            drafting: "编写中",
            submitted: "已报送",
            in_review: "审核中",
            rectification: "整改中",
            approved: "审核通过",
            finalized: "已定稿",
          };
          const issueStatusLabels: Record<string, string> = {
            open: "待答复",
            responded: "待复核",
            resolved: "已解决",
            closed: "已关闭",
          };
          const eventItems = workflowEvents[row.report_id] ?? [];
          const issues = reportIssues[row.report_id] ?? [];
          return (
            <Space direction="vertical" size={12} style={{ width: "100%" }}>
              <Card size="small" title="报告级审核与整改">
                <Space wrap style={{ marginBottom: 8 }}>
                  <Tag color={detail.workflow_status === "finalized" ? "success" : detail.workflow_status === "rectification" ? "warning" : "processing"}>
                    {statusLabels[detail.workflow_status] ?? detail.workflow_status}
                  </Tag>
                  {detail.reviewer_user_id ? (
                    <Typography.Text type="secondary">审核人用户 ID：{detail.reviewer_user_id}</Typography.Text>
                  ) : null}
                  <Typography.Text type="secondary">整改事项：{issues.length}</Typography.Text>
                </Space>
                <Space wrap style={{ marginBottom: 10 }}>
                  {detail.workflow_status !== "finalized" && canCreateIssues ? (
                    <Button size="small" onClick={() => setIssueModalReport(row)}>
                      登记审核问题
                    </Button>
                  ) : null}
                  {canEditReport && canManageReviewAssignment ? (
                    <>
                      <Select
                        showSearch
                        optionFilterProp="label"
                        allowClear
                        size="small"
                        style={{ width: 280 }}
                        placeholder="选择项目独立审核人"
                        value={reviewerIdValue || undefined}
                        options={reviewerOptions}
                        onChange={(value) => setReviewerInputs((current) => ({
                          ...current, [row.report_id]: value ?? "",
                        }))}
                      />
                      <Button
                        size="small"
                        type="primary"
                        loading={transitioningReport === row.report_id}
                        disabled={!reviewerIdValue || !reviewerOptions.some((option) => option.value === reviewerIdValue)}
                        onClick={() => {
                          void (async () => {
                            setTransitioningReport(row.report_id);
                            try {
                              await assetReviewApi.submitReportForReview(
                                row.report_id,
                                Number(reviewerIdValue),
                                workflowComments[row.report_id] ?? "",
                              );
                              message.success("报告已提交独立审核");
                              await loadReportDetails(row);
                              await load();
                            } catch (error) {
                              message.error(error instanceof Error ? error.message : "报告提交失败");
                            } finally {
                              setTransitioningReport(undefined);
                            }
                          })();
                        }}
                      >
                        {detail.workflow_status === "rectification" ? "重新报送审核" : "提交独立审核"}
                      </Button>
                    </>
                  ) : null}
                  {canManageReviewAssignment && ["submitted", "in_review"].includes(detail.workflow_status) ? (
                    <>
                      <Select
                        showSearch
                        optionFilterProp="label"
                        allowClear
                        size="small"
                        style={{ width: 280 }}
                        placeholder="选择新的独立审核人"
                        value={reviewerInputs[row.report_id] ?? undefined}
                        options={reviewerOptions.filter((option) => option.value !== String(detail.reviewer_user_id ?? ""))}
                        onChange={(value) => setReviewerInputs((current) => ({
                          ...current, [row.report_id]: value ?? "",
                        }))}
                      />
                      <Input
                        size="small"
                        style={{ width: 240 }}
                        placeholder="审核任务转交原因（必填）"
                        value={handoverComments[row.report_id] ?? ""}
                        onChange={(event) => setHandoverComments((current) => ({
                          ...current, [row.report_id]: event.target.value,
                        }))}
                      />
                      <Button
                        size="small"
                        loading={transitioningReport === row.report_id}
                        disabled={!reviewerInputs[row.report_id] || !reviewerOptions.some((option) => option.value === reviewerInputs[row.report_id]) || !(handoverComments[row.report_id] ?? "").trim()}
                        onClick={() => {
                          void (async () => {
                            setTransitioningReport(row.report_id);
                            try {
                              await assetReviewApi.reassignReportIndependentReviewer(
                                row.report_id,
                                Number(reviewerInputs[row.report_id]),
                                handoverComments[row.report_id],
                              );
                              message.success("独立审核任务已转交");
                              setReviewerInputs((current) => ({ ...current, [row.report_id]: "" }));
                              setHandoverComments((current) => ({ ...current, [row.report_id]: "" }));
                              await loadReportDetails(row);
                              await load();
                            } catch (error) {
                              message.error(error instanceof Error ? error.message : "审核任务转交失败");
                            } finally {
                              setTransitioningReport(undefined);
                            }
                          })();
                        }}
                      >
                        转交审核任务
                      </Button>
                      <Input
                        size="small"
                        style={{ width: 300 }}
                        placeholder="审核意见；退回整改时必填"
                        value={workflowComments[row.report_id] ?? ""}
                        onChange={(event) => setWorkflowComments((current) => ({
                          ...current, [row.report_id]: event.target.value,
                        }))}
                      />
                      <Button
                        size="small"
                        danger
                        loading={transitioningReport === row.report_id}
                        onClick={() => {
                          void (async () => {
                            setTransitioningReport(row.report_id);
                            try {
                              await assetReviewApi.reviewReportSubmission(
                                row.report_id, "request_changes", workflowComments[row.report_id] ?? "",
                              );
                              message.success("已退回报告并要求整改");
                              await loadReportDetails(row);
                              await load();
                            } catch (error) {
                              message.error(error instanceof Error ? error.message : "退回整改失败");
                            } finally {
                              setTransitioningReport(undefined);
                            }
                          })();
                        }}
                      >
                        退回整改
                      </Button>
                      <Button
                        size="small"
                        type="primary"
                        loading={transitioningReport === row.report_id}
                        onClick={() => {
                          void (async () => {
                            setTransitioningReport(row.report_id);
                            try {
                              await assetReviewApi.reviewReportSubmission(
                                row.report_id, "approve", workflowComments[row.report_id] ?? "",
                              );
                              message.success("独立审核通过");
                              await loadReportDetails(row);
                              await load();
                            } catch (error) {
                              message.error(error instanceof Error ? error.message : "审核通过失败");
                            } finally {
                              setTransitioningReport(undefined);
                            }
                          })();
                        }}
                      >
                        审核通过
                      </Button>
                    </>
                  ) : null}
                  {detail.workflow_status === "approved" ? (
                    <Button
                      size="small"
                      type="primary"
                      loading={transitioningReport === row.report_id}
                      onClick={() => {
                        void (async () => {
                          setTransitioningReport(row.report_id);
                          try {
                            await assetReviewApi.finalizeReport(
                              row.report_id, workflowComments[row.report_id] ?? "",
                            );
                            message.success("报告已定稿");
                            await loadReportDetails(row);
                            await load();
                          } catch (error) {
                            message.error(error instanceof Error ? error.message : "报告定稿失败");
                          } finally {
                            setTransitioningReport(undefined);
                          }
                        })();
                      }}
                    >
                      定稿出具
                    </Button>
                  ) : null}
                </Space>
                {issues.length ? (
                  <Space direction="vertical" size={8} style={{ width: "100%" }}>
                    {issues.map((issue) => (
                      <Card key={issue.issue_id} size="small">
                        <Space wrap>
                          <Tag color={issue.severity === "critical" ? "error" : issue.severity === "major" ? "warning" : "default"}>
                            {issue.severity === "critical" ? "重大问题" : issue.severity === "major" ? "一般问题" : "提示"}
                          </Tag>
                          <Tag>{issueStatusLabels[issue.status] ?? issue.status}</Tag>
                          {issue.section_code ? <Tag>章节 {issue.section_code}</Tag> : null}
                          <Typography.Text strong>{issue.title}</Typography.Text>
                        </Space>
                        <Typography.Paragraph style={{ marginTop: 6, marginBottom: 4 }}>
                          {issue.description}
                        </Typography.Paragraph>
                        {issue.response_text ? (
                          <Typography.Text type="secondary">答复：{issue.response_text}</Typography.Text>
                        ) : null}
                        {(issue.status === "open" && ["project_owner", "preparer"].includes(memberRole ?? "")) || (issue.status === "responded" && detail.workflow_status === "drafting" && memberRole === "project_owner") || (issue.status === "responded" && detail.workflow_status === "rectification" && memberRole === "independent_reviewer") ? (
                          <Space.Compact style={{ width: "100%", marginTop: 8 }}>
                            <Input
                              size="small"
                              placeholder={issue.status === "open" ? "填写整改答复" : "填写问题复核意见"}
                              value={issueResponses[issue.issue_id] ?? ""}
                              onChange={(event) => setIssueResponses((current) => ({
                                ...current, [issue.issue_id]: event.target.value,
                              }))}
                              maxLength={10000}
                            />
                            <Button
                              size="small"
                              type="primary"
                              loading={savingIssue === issue.issue_id}
                              onClick={() => void updateReportIssue(row, issue)}
                            >
                              {issue.status === "open" ? "提交整改答复" : "确认问题解决"}
                            </Button>
                          </Space.Compact>
                        ) : null}
                      </Card>
                    ))}
                  </Space>
                ) : (
                  <Typography.Text type="secondary">尚无报告级审核问题记录。</Typography.Text>
                )}
                <div style={{ borderTop: "1px solid #f0f0f0", margin: "12px 0" }} />
                <Typography.Text strong>流程事件</Typography.Text>
                {eventItems.length ? eventItems.map((event) => (
                  <div key={event.event_id} style={{ padding: "6px 0", borderBottom: "1px solid #f0f0f0" }}>
                    <Space wrap>
                      <Tag>{event.event_type}</Tag>
                      <Typography.Text type="secondary">
                        {new Date(event.created_at * 1000).toLocaleString()}
                      </Typography.Text>
                      <Typography.Text type="secondary">操作人：{event.actor_user_id}</Typography.Text>
                    </Space>
                    {event.comment ? <Typography.Paragraph style={{ margin: "4px 0 0" }}>{event.comment}</Typography.Paragraph> : null}
                  </div>
                )) : <Typography.Text type="secondary">暂无流程事件。</Typography.Text>}
              </Card>
              {(detail.sections ?? []).map((section) => {
                const key = chapterKey(row.report_id, section.section_code);
                const drafts = chapterDrafts[key] ?? [];
                return (
                  <Card
                    key={section.section_code}
                    size="small"
                    title={`${section.ordinal}. ${section.section_name}`}
                    extra={
                      <Space wrap>
                        <Button
                          size="small"
                          loading={queueingChapter === key}
                          disabled={!canPrepareReport}
                          onClick={() => void enqueueChapter(row, section)}
                        >
                          后台生成
                        </Button>
                        <Button
                          size="small"
                          type="primary"
                          loading={generatingChapter === key}
                          disabled={!canPrepareReport}
                          onClick={() => void generateChapter(row, section)}
                        >
                          即时生成
                        </Button>
                      </Space>
                    }
                  >
                    <Typography.Text type="secondary">
                      必需字段：{section.required_field_codes.join("、") || "未配置"}
                      {section.missing_field_codes.length
                        ? `；报告生成时缺失：${section.missing_field_codes.join("、")}`
                        : ""}
                      {section.ambiguous_field_codes?.length
                        ? `；存在多范围候选、需明确币种/合并口径：${section.ambiguous_field_codes.join("、")}`
                        : ""}
                    </Typography.Text>
                    {drafts.length > 1 ? (
                      <Button
                        size="small"
                        style={{ marginTop: 8 }}
                        onClick={() => compareLatestChapterVersions(drafts)}
                      >
                        对比最新两个版本
                      </Button>
                    ) : null}
                    {drafts.map((draft) => (
                      <Card key={draft.draft_id} size="small" style={{ marginTop: 10 }}>
                        <Space wrap>
                          <Tag color="processing">草稿 v{draft.version}</Tag>
                          <Tag>{draft.model_ref}</Tag>
                          <Typography.Text type="secondary">
                            {new Date(draft.created_at * 1000).toLocaleString()}
                          </Typography.Text>
                        </Space>
                        <Typography.Paragraph style={{ whiteSpace: "pre-wrap", marginTop: 10 }}>
                          {draft.content_markdown}
                        </Typography.Paragraph>
                        <Space wrap style={{ marginTop: 8 }}>
                          {draft.status === "draft" && drafts[0]?.draft_id === draft.draft_id ? (
                            <>
                              <Input
                                size="small"
                                style={{ width: 300 }}
                                placeholder="审核意见（存在缺失资料或警示时必填）"
                                value={reviewComments[draft.draft_id] ?? ""}
                                disabled={!canReviewChapter}
                                onChange={(event) => setReviewComments((current) => ({
                                  ...current,
                                  [draft.draft_id]: event.target.value,
                                }))}
                                maxLength={4000}
                              />
                              <Button size="small" disabled={!canPrepareReport} onClick={() => openEditor(draft)}>人工修改</Button>
                              <Popconfirm
                                title="确认接受本章节？"
                                description="接受后将记录审核事件，原始草稿仍保留。"
                                onConfirm={() => void reviewDraft(draft, "accepted")}
                              >
                                <Button size="small" type="primary" disabled={!canReviewChapter} loading={reviewingDraft === draft.draft_id}>审核通过</Button>
                              </Popconfirm>
                              <Popconfirm
                                title="确认退回本章节？"
                                description="退回后可通过人工修改生成新版本。"
                                onConfirm={() => void reviewDraft(draft, "rejected")}
                              >
                                <Button size="small" danger disabled={!canReviewChapter} loading={reviewingDraft === draft.draft_id}>退回修改</Button>
                              </Popconfirm>
                            </>
                          ) : (
                            <Tag color={draft.status === "accepted" ? "success" : draft.status === "rejected" ? "error" : "default"}>
                              {draft.status === "accepted" ? "已确认" : draft.status === "rejected" ? "已退回" : "历史版本"}
                            </Tag>
                          )}
                        </Space>
                        {draft.citations.length ? (
                          <Space direction="vertical" size={4} style={{ width: "100%" }}>
                            <Typography.Text type="secondary">
                              事实引用：{draft.citations.map((item) => item.fact_version_id).join("、")}
                            </Typography.Text>
                            <Button size="small" type="link" style={{ paddingInline: 0 }} onClick={() => void openProvenance(draft)}>
                              查看证据来源与生成依据
                            </Button>
                          </Space>
                        ) : (
                          <Button size="small" type="link" style={{ paddingInline: 0 }} onClick={() => void openProvenance(draft)}>
                            查看生成上下文
                          </Button>
                        )}
                        {draft.missing_data.length ? (
                          <Alert type="warning" showIcon message={`缺失资料：${draft.missing_data.join("、")}`} style={{ marginTop: 8 }} />
                        ) : null}
                        {draft.warnings.length ? (
                          <Alert type="warning" showIcon message={draft.warnings.join("；")} style={{ marginTop: 8 }} />
                        ) : null}
                      </Card>
                    ))}
                  </Card>
                );
              })}
            </Space>
          );
        }}
      />
      <Modal
        title={provenanceDraft ? `章节证据追溯 · ${provenanceDraft.section_code} · v${provenanceDraft.version}` : "章节证据追溯"}
        open={Boolean(provenanceDraft)}
        onCancel={closeProvenance}
        footer={<Button onClick={closeProvenance}>关闭</Button>}
        width={900}
        destroyOnClose
      >
        {loadingProvenance ? <Alert type="info" message="正在读取生成时保存的证据快照……" /> : null}
        {!loadingProvenance && provenance ? (
          <Space direction="vertical" size={12} style={{ width: "100%" }}>
            <Card size="small" title="生成上下文摘要">
              <Space wrap>
                <Tag color="blue">模型：{provenance.model_ref || "未记录"}</Tag>
                <Tag>提示词版本：{provenance.prompt_version || "未记录"}</Tag>
                <Tag color="success">可追溯引用：{provenance.traceable_citation_count}</Tag>
                <Tag color={provenance.unresolved_citations.length ? "warning" : "success"}>
                  无法解析：{provenance.unresolved_citations.length}
                </Tag>
                <Tag>证据数：{provenance.evidence_count}</Tag>
              </Space>
              <Typography.Paragraph copyable style={{ marginTop: 8, marginBottom: 4 }}>
                Evidence SHA-256：{provenance.evidence_manifest_sha256 || "未记录"}
              </Typography.Paragraph>
              <Typography.Paragraph copyable style={{ marginBottom: 4 }}>
                Prompt SHA-256：{provenance.prompt_sha256 || "未记录"}
              </Typography.Paragraph>
              <Typography.Paragraph copyable style={{ marginBottom: 0 }}>
                Prompt Profile SHA-256：{provenance.prompt_profile_sha256 || "未记录"}
              </Typography.Paragraph>
            </Card>
            <Typography.Title level={5}>引用与原始事实</Typography.Title>
            {provenance.citations.length ? provenance.citations.map((item, index) => (
              <Card size="small" key={String(item.evidence.fact_version_id || index)} title={String(item.evidence.field_code || "未命名字段")}>
                <Descriptions size="small" column={2}>
                  <Descriptions.Item label="事实版本">{String(item.evidence.fact_version_id || "—")}</Descriptions.Item>
                  <Descriptions.Item label="事实值">{String(item.evidence.value ?? "—")}</Descriptions.Item>
                  <Descriptions.Item label="单位">{String(item.evidence.unit || "—")}</Descriptions.Item>
                  <Descriptions.Item label="评估对象">{String(item.evidence.subject_key || "—")}</Descriptions.Item>
                  <Descriptions.Item label="评估期间">{String(item.evidence.period_key || "—")}</Descriptions.Item>
                  <Descriptions.Item label="来源文件">{String(item.evidence.source_document_id || "—")}</Descriptions.Item>
                  <Descriptions.Item label="来源定位" span={2}>
                    <Typography.Text code>{JSON.stringify(item.evidence.source_locator || {})}</Typography.Text>
                  </Descriptions.Item>
                </Descriptions>
                <Typography.Text type="secondary">引用内容：{JSON.stringify(item.citation)}</Typography.Text>
              </Card>
            )) : <Alert type="info" message="该章节没有可解析的事实引用。" />}
            {provenance.unresolved_citations.length ? (
              <Alert
                type="warning"
                showIcon
                message="存在无法追溯的引用"
                description={<pre style={{ whiteSpace: "pre-wrap", marginBottom: 0 }}>{JSON.stringify(provenance.unresolved_citations, null, 2)}</pre>}
              />
            ) : null}
          </Space>
        ) : null}
        {!loadingProvenance && !provenance ? <Empty description="暂无可用的证据快照" /> : null}
      </Modal>
      <Modal
        title="登记报告审核问题"
        open={Boolean(issueModalReport)}
        onCancel={() => setIssueModalReport(undefined)}
        onOk={() => void submitReportIssue()}
        confirmLoading={savingIssue === issueModalReport?.report_id}
        okText="登记问题"
        cancelText="取消"
      >
        <Space direction="vertical" style={{ width: "100%" }} size={10}>
          <Input
            placeholder="问题标题"
            value={issueTitle}
            onChange={(event) => setIssueTitle(event.target.value)}
            maxLength={300}
          />
          <Input.TextArea
            placeholder="问题描述、整改要求或需要补充核实的事项"
            value={issueDescription}
            onChange={(event) => setIssueDescription(event.target.value)}
            maxLength={10000}
            autoSize={{ minRows: 3, maxRows: 8 }}
          />
          <Select
            style={{ width: "100%" }}
            value={issueSeverity}
            onChange={(value: "low" | "major" | "critical") => setIssueSeverity(value)}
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
            value={issueSectionCode}
            onChange={setIssueSectionCode}
            options={(issueModalReport
              ? reportDetails[issueModalReport.report_id]?.sections ?? []
              : []).map((section) => ({
                value: section.section_code,
                label: section.ordinal + ". " + section.section_name,
              }))}
          />
        </Space>
      </Modal>
      <Modal
        title="人工完善章节"
        open={Boolean(editingDraft)}
        onCancel={() => setEditingDraft(undefined)}
        onOk={() => void saveRevision()}
        confirmLoading={savingEdit}
        okText="保存为新版本"
        cancelText="取消"
        width={860}
      >
        <Alert
          type="info"
          showIcon
          message="本次修改会创建新的章节版本，原 AI 草稿及其事实引用记录不会被覆盖。"
          style={{ marginBottom: 12 }}
        />
        <Input.TextArea
          value={editContent}
          onChange={(event) => setEditContent(event.target.value)}
          autoSize={{ minRows: 12, maxRows: 24 }}
          maxLength={100000}
          showCount
        />
      </Modal>
      <Modal
        title="章节版本对比"
        open={Boolean(versionCompare)}
        onCancel={() => setVersionCompare(undefined)}
        footer={null}
        width={1100}
      >
        {versionCompare ? (
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(2, minmax(0, 1fr))",
              gap: 16,
              maxHeight: "65vh",
              overflow: "auto",
            }}
          >
            <Card size="small" title={`旧版本 v${versionCompare.older.version}`}>
              <Typography.Paragraph style={{ whiteSpace: "pre-wrap" }}>
                {versionCompare.older.content_markdown}
              </Typography.Paragraph>
            </Card>
            <Card size="small" title={`新版本 v${versionCompare.newer.version}`}>
              <Typography.Paragraph style={{ whiteSpace: "pre-wrap" }}>
                {versionCompare.newer.content_markdown}
              </Typography.Paragraph>
            </Card>
          </div>
        ) : null}
      </Modal>
      {reports[0]?.generation_summary.unresolved_variables.length ? (
        <Typography.Text type="secondary">最近一次初稿尚有变量待补充：{reports[0].generation_summary.unresolved_variables.join("、")}</Typography.Text>
      ) : null}
      </Card>
    </>
  );
}
