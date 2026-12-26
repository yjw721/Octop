import { useCallback, useEffect, useState } from "react";
import { Alert, Button, Card, Col, Divider, Empty, Input, InputNumber, Modal, Row, Select, Space, Statistic, Table, Tag, Typography, message } from "antd";
import type { ColumnsType } from "antd/es/table";
import { RefreshCw } from "lucide-react";
import { assetReviewApi } from "../../api/modules/assetReview";
import BillingSlaNotificationPanel from "./BillingSlaNotificationPanel";
import type {
  AssetReviewBillingAnalytics,
  AssetReviewBillingReviewTask,
  AssetReviewBillingReviewTaskEvent,
  AssetReviewBillingReviewTaskDetail,
  AssetReviewBillingReviewTaskEvidence,
  AssetReviewBillingReviewTaskNote,
  AssetReviewBillingSlaPolicy,
  AssetReviewBillingSlaSummary,
  AssetReviewBillingTaskExtensionRequest,
  AssetReviewBillingOverdueTask,
  AssetReviewProjectMember,
  AssetReviewBillingImport,
  AssetReviewBillingImportBatch,
  AssetReviewBillingImportLine,
  AssetReviewUnbilledInvocation,
  AssetReviewBillingMapping,
  AssetReviewBillingMappingEvent,
  AssetReviewBillingMappingValidation,
} from "../../api/modules/assetReview";

const { TextArea } = Input;

export default function ModelBillingPanel({ projectId }: { projectId: string }) {
  const [mappings, setMappings] = useState<AssetReviewBillingMapping[]>([]);
  const [mappingEvents, setMappingEvents] = useState<AssetReviewBillingMappingEvent[]>([]);
  const [mappingValidations, setMappingValidations] = useState<AssetReviewBillingMappingValidation[]>([]);
  const [mappingValidationLoading, setMappingValidationLoading] = useState(false);
  const [mappingPublishLoading, setMappingPublishLoading] = useState(false);
  const [mappingDisableLoading, setMappingDisableLoading] = useState(false);
  const [mappingHistoryOpen, setMappingHistoryOpen] = useState(false);
  const [mappingHistoryLoading, setMappingHistoryLoading] = useState(false);
  const [imports, setImports] = useState<AssetReviewBillingImport[]>([]);
  const [billingBatches, setBillingBatches] = useState<AssetReviewBillingImportBatch[]>([]);
  const [mappingLoading, setMappingLoading] = useState(false);
  const [importLoading, setImportLoading] = useState(false);
  const [providerKey, setProviderKey] = useState("");
  const [modelProviderName, setModelProviderName] = useState("");
  const [mappingVersion, setMappingVersion] = useState("");
  const [fieldMapText, setFieldMapText] = useState("");
  const [selectedMapping, setSelectedMapping] = useState<string>();
  const [sourceFilename, setSourceFilename] = useState("");
  const [recordsText, setRecordsText] = useState("");
  const [billingFile, setBillingFile] = useState<File>();
  const [billingFiles, setBillingFiles] = useState<File[]>([]);
  const [worksheetOptions, setWorksheetOptions] = useState<Record<string, Array<{ label: string; value: string }>>>({});
  const [worksheetSelections, setWorksheetSelections] = useState<Record<string, string>>({});
  const [worksheetLoading, setWorksheetLoading] = useState<Record<string, boolean>>({});
  const [fileBatchResults, setFileBatchResults] = useState<Array<{
    filename: string;
    status: "succeeded" | "failed";
    parsed_record_count?: number;
    import_id?: string;
    error?: string;
  }>>([]);
  const [sheetName, setSheetName] = useState("");
  const [mappingPreview, setMappingPreview] = useState<Awaited<ReturnType<typeof assetReviewApi.previewBillingFileMapping>>>();
  const [previewLoading, setPreviewLoading] = useState(false);
  const [linesOpen, setLinesOpen] = useState(false);
  const [activeImportId, setActiveImportId] = useState<string>();
  const [linePage, setLinePage] = useState(1);
  const [lineMatchStatus, setLineMatchStatus] = useState<AssetReviewBillingImportLine["match_status"]>();
  const linePageSize = 50;
  const [lines, setLines] = useState<AssetReviewBillingImportLine[]>([]);
  const [lineTotal, setLineTotal] = useState(0);
  const [linesLoading, setLinesLoading] = useState(false);
  const [reviewLine, setReviewLine] = useState<AssetReviewBillingImportLine>();
  const [reviewDecision, setReviewDecision] = useState<"confirm" | "reject">("confirm");
  const [reviewRationale, setReviewRationale] = useState("");
  const [reviewInvocationId, setReviewInvocationId] = useState("");
  const [reviewSubmitting, setReviewSubmitting] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyEvents, setHistoryEvents] = useState<Array<Record<string, unknown>>>([]);
  const [billingAnalytics, setBillingAnalytics] = useState<AssetReviewBillingAnalytics>();
  const [analyticsLoading, setAnalyticsLoading] = useState(false);
  const [analyticsProvider, setAnalyticsProvider] = useState("");
  const [analyticsModel, setAnalyticsModel] = useState("");
  const [analyticsCurrency, setAnalyticsCurrency] = useState("");
  const [analyticsStatus, setAnalyticsStatus] = useState<string>();
  const [analyticsStartDate, setAnalyticsStartDate] = useState("");
  const [analyticsEndDate, setAnalyticsEndDate] = useState("");
  const [unbilledOpen, setUnbilledOpen] = useState(false);
  const [unbilledLoading, setUnbilledLoading] = useState(false);
  const [unbilledItems, setUnbilledItems] = useState<AssetReviewUnbilledInvocation[]>([]);
  const [unbilledTotal, setUnbilledTotal] = useState(0);
  const [unbilledPage, setUnbilledPage] = useState(1);
  const unbilledPageSize = 50;
  const [reviewTasks, setReviewTasks] = useState<AssetReviewBillingReviewTask[]>([]);
  const [reviewTaskMembers, setReviewTaskMembers] = useState<AssetReviewProjectMember[]>([]);
  const [reviewTaskStatus, setReviewTaskStatus] = useState<string>();
  const [reviewTaskLoading, setReviewTaskLoading] = useState(false);
  const [reviewTaskGenerating, setReviewTaskGenerating] = useState(false);
  const [reviewTaskTotal, setReviewTaskTotal] = useState(0);
  const [selectedReviewTaskIds, setSelectedReviewTaskIds] = useState<string[]>([]);
  const [bulkReviewAssignee, setBulkReviewAssignee] = useState<number>();
  const [bulkReviewAssigning, setBulkReviewAssigning] = useState(false);
  const [slaPolicies, setSlaPolicies] = useState<AssetReviewBillingSlaPolicy[]>([]);
  const [slaTaskType, setSlaTaskType] = useState("");
  const [slaDurationSeconds, setSlaDurationSeconds] = useState<number | null>(null);
  const [slaSaving, setSlaSaving] = useState(false);
  const [selectedSlaTaskType, setSelectedSlaTaskType] = useState<string>();
  const [overdueTasks, setOverdueTasks] = useState<AssetReviewBillingOverdueTask[]>([]);
  const [overdueLoading, setOverdueLoading] = useState(false);
  const [slaSummary, setSlaSummary] = useState<AssetReviewBillingSlaSummary>();
  const [slaSummaryLoading, setSlaSummaryLoading] = useState(false);
  const [slaSummaryTaskType, setSlaSummaryTaskType] = useState<string>();
  const [slaSummaryAssignee, setSlaSummaryAssignee] = useState<number>();
  const [slaSummaryStartDate, setSlaSummaryStartDate] = useState("");
  const [slaSummaryEndDate, setSlaSummaryEndDate] = useState("");
  const [extensionRequests, setExtensionRequests] = useState<AssetReviewBillingTaskExtensionRequest[]>([]);
  const [extensionRequestStatus, setExtensionRequestStatus] = useState<"pending" | "approved" | "rejected" | undefined>("pending");
  const [extensionRequestsLoading, setExtensionRequestsLoading] = useState(false);
  const [extensionDueAt, setExtensionDueAt] = useState("");
  const [extensionRationale, setExtensionRationale] = useState("");
  const [extensionSubmitting, setExtensionSubmitting] = useState(false);
  const [extensionDecisionTarget, setExtensionDecisionTarget] = useState<AssetReviewBillingTaskExtensionRequest>();
  const [extensionDecision, setExtensionDecision] = useState<"approved" | "rejected">("approved");
  const [extensionDecisionComment, setExtensionDecisionComment] = useState("");
  const [extensionDecisionSubmitting, setExtensionDecisionSubmitting] = useState(false);
  const [extensionEventsOpen, setExtensionEventsOpen] = useState(false);
  const [extensionEvents, setExtensionEvents] = useState<Array<Record<string, unknown>>>([]);
  const [extensionEventsLoading, setExtensionEventsLoading] = useState(false);

  const [reviewTaskPage, setReviewTaskPage] = useState(1);
  const reviewTaskPageSize = 20;
  const [reviewTaskDetailOpen, setReviewTaskDetailOpen] = useState(false);
  const [reviewTaskDetailLoading, setReviewTaskDetailLoading] = useState(false);
  const [reviewTaskDetail, setReviewTaskDetail] = useState<AssetReviewBillingReviewTaskDetail>();
  const [reviewTaskEvidence, setReviewTaskEvidence] = useState<AssetReviewBillingReviewTaskEvidence[]>([]);
  const [reviewTaskEvidenceLoading, setReviewTaskEvidenceLoading] = useState(false);
  const [reviewTaskEvidenceUploading, setReviewTaskEvidenceUploading] = useState(false);
  const [reviewTaskEvidenceDescription, setReviewTaskEvidenceDescription] = useState("");
  const [reviewTaskNotes, setReviewTaskNotes] = useState<AssetReviewBillingReviewTaskNote[]>([]);
  const [reviewTaskNotesLoading, setReviewTaskNotesLoading] = useState(false);
  const [reviewTaskNoteType, setReviewTaskNoteType] = useState<AssetReviewBillingReviewTaskNote["note_type"]>("review");
  const [reviewTaskNoteContent, setReviewTaskNoteContent] = useState("");
  const [reviewTaskNoteParentId, setReviewTaskNoteParentId] = useState<string>();
  const [reviewTaskNoteEvidenceIds, setReviewTaskNoteEvidenceIds] = useState<string[]>([]);
  const [reviewTaskNoteSubmitting, setReviewTaskNoteSubmitting] = useState(false);
  const [reviewTaskHistoryOpen, setReviewTaskHistoryOpen] = useState(false);
  const [reviewTaskHistory, setReviewTaskHistory] = useState<AssetReviewBillingReviewTaskEvent[]>([]);
  const [reviewTaskHistoryLoading, setReviewTaskHistoryLoading] = useState(false);




  const loadBillingAnalytics = useCallback(async () => {
    if (analyticsStartDate && analyticsEndDate && analyticsStartDate > analyticsEndDate) {
      message.warning("开始日期不能晚于结束日期");
      return;
    }
    setAnalyticsLoading(true);
    try {
      const createdAfter = analyticsStartDate
        ? Math.floor(new Date(`${analyticsStartDate}T00:00:00`).getTime() / 1000)
        : undefined;
      const createdBefore = analyticsEndDate
        ? Math.floor((new Date(`${analyticsEndDate}T00:00:00`).getTime() + 86400000) / 1000)
        : undefined;
      const result = await assetReviewApi.getBillingAnalytics(projectId, {
        providerKey: analyticsProvider.trim() || undefined,
        modelRef: analyticsModel.trim() || undefined,
        currency: analyticsCurrency.trim().toUpperCase() || undefined,
        matchStatus: analyticsStatus,
        createdAfter,
        createdBefore,
      });
      setBillingAnalytics(result);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "账单统计与差异分析加载失败");
    } finally {
      setAnalyticsLoading(false);
    }
  }, [analyticsCurrency, analyticsEndDate, analyticsModel, analyticsProvider, analyticsStartDate, analyticsStatus, projectId]);

  useEffect(() => {
    let active = true;
    setAnalyticsLoading(true);
    assetReviewApi.getBillingAnalytics(projectId)
      .then((result) => { if (active) setBillingAnalytics(result); })
      .catch((error) => { if (active) message.error(error instanceof Error ? error.message : "账单统计与差异分析加载失败"); })
      .finally(() => { if (active) setAnalyticsLoading(false); });
    return () => { active = false; };
  }, [projectId]);

  const loadReviewTasks = useCallback(async (page = 1, status = reviewTaskStatus) => {
    setSelectedReviewTaskIds([]);
    setReviewTaskLoading(true);
    try {
      const [taskResult, memberResult] = await Promise.all([
        assetReviewApi.listBillingReviewTasks(projectId, {
          status, limit: reviewTaskPageSize, offset: (page - 1) * reviewTaskPageSize,
        }),
        assetReviewApi.listProjectMembers(projectId),
      ]);
      setReviewTasks(taskResult.items);
      setReviewTaskTotal(taskResult.total);
      setReviewTaskPage(page);
      setReviewTaskMembers(memberResult.items.filter((member) => !member.disabled));
    } catch (error) {
      message.error(error instanceof Error ? error.message : "账单复核任务加载失败");
    } finally {
      setReviewTaskLoading(false);
    }
  }, [projectId, reviewTaskStatus]);


  const loadBillingSlaPolicies = useCallback(async () => {
    try {
      const result = await assetReviewApi.listBillingSlaPolicies(projectId);
      setSlaPolicies(result.items);
      if (selectedSlaTaskType && !result.items.some((item) => item.enabled && item.task_type === selectedSlaTaskType)) {
        setSelectedSlaTaskType(undefined);
      }
    } catch (error) {
      message.error(error instanceof Error ? error.message : "SLA 策略加载失败");
    }
  }, [projectId, selectedSlaTaskType]);

  useEffect(() => {
    void loadBillingSlaPolicies();
  }, [loadBillingSlaPolicies]);

  const saveBillingSlaPolicy = async () => {
    if (!slaTaskType.trim() || !slaDurationSeconds || slaDurationSeconds <= 0) {
      message.warning("请填写任务类型和正整数处理时长（秒）");
      return;
    }
    setSlaSaving(true);
    try {
      await assetReviewApi.saveBillingSlaPolicy(projectId, {
        task_type: slaTaskType.trim(),
        duration_seconds: Math.floor(slaDurationSeconds),
        enabled: true,
      });
      message.success("SLA 策略已保存并记录版本");
      setSelectedSlaTaskType(slaTaskType.trim());
      await loadBillingSlaPolicies();
    } catch (error) {
      message.error(error instanceof Error ? error.message : "SLA 策略保存失败");
    } finally {
      setSlaSaving(false);
    }
  };

  const loadBillingSlaSummary = useCallback(async (
    filters: { taskType?: string; assignedTo?: number; createdAfter?: number; createdBefore?: number } = {},
  ) => {
    if (filters.createdAfter !== undefined && filters.createdBefore !== undefined && filters.createdAfter > filters.createdBefore) {
      message.warning("统计开始日期不能晚于结束日期");
      return;
    }
    setSlaSummaryLoading(true);
    try {
      const result = await assetReviewApi.getBillingReviewSlaSummary(projectId, filters);
      setSlaSummary(result);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "SLA 运营统计加载失败");
    } finally {
      setSlaSummaryLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    void loadBillingSlaSummary();
  }, [loadBillingSlaSummary]);

  const loadOverdueBillingTasks = async () => {
    setOverdueLoading(true);
    try {
      const result = await assetReviewApi.listOverdueBillingReviewTasks(projectId, { limit: 100 });
      setOverdueTasks(result.items);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "逾期任务加载失败");
    } finally {
      setOverdueLoading(false);
    }
  };

  const loadBillingTaskExtensionRequests = useCallback(async (status = extensionRequestStatus) => {
    setExtensionRequestsLoading(true);
    try {
      const result = await assetReviewApi.listBillingTaskExtensionRequests(projectId, {
        status, limit: 100, offset: 0,
      });
      setExtensionRequests(result.items);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "延期申请列表加载失败");
    } finally {
      setExtensionRequestsLoading(false);
    }
  }, [extensionRequestStatus, projectId]);

  useEffect(() => {
    void loadBillingTaskExtensionRequests();
  }, [loadBillingTaskExtensionRequests]);

  const submitBillingTaskExtensionRequest = async () => {
    if (!reviewTaskDetail) return;
    const requestedDueAt = extensionDueAt ? Math.floor(new Date(extensionDueAt).getTime() / 1000) : NaN;
    if (!Number.isFinite(requestedDueAt) || requestedDueAt <= Math.max(Date.now() / 1000, reviewTaskDetail.due_at ?? 0)) {
      message.warning("新截止时间必须晚于当前时间和原截止时间");
      return;
    }
    if (!extensionRationale.trim()) {
      message.warning("请填写延期理由");
      return;
    }
    setExtensionSubmitting(true);
    try {
      await assetReviewApi.createBillingTaskExtensionRequest(projectId, reviewTaskDetail.task_id, {
        requested_due_at: requestedDueAt,
        rationale: extensionRationale.trim(),
      });
      message.success("延期申请已提交，等待项目负责人审批");
      setExtensionDueAt("");
      setExtensionRationale("");
      await loadBillingTaskExtensionRequests();
      const refreshed = await assetReviewApi.getBillingReviewTaskDetail(projectId, reviewTaskDetail.task_id);
      setReviewTaskDetail(refreshed);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "延期申请提交失败");
    } finally {
      setExtensionSubmitting(false);
    }
  };

  const decideBillingTaskExtensionRequest = async () => {
    if (!extensionDecisionTarget) return;
    if (!extensionDecisionComment.trim()) {
      message.warning("请填写审批意见，批准或驳回均需留存理由");
      return;
    }
    setExtensionDecisionSubmitting(true);
    try {
      await assetReviewApi.decideBillingTaskExtensionRequest(projectId, extensionDecisionTarget.request_id, {
        decision: extensionDecision,
        comment: extensionDecisionComment.trim(),
      });
      message.success(extensionDecision === "approved" ? "延期申请已批准" : "延期申请已驳回");
      setExtensionDecisionTarget(undefined);
      setExtensionDecisionComment("");
      await Promise.all([loadBillingTaskExtensionRequests(), loadOverdueBillingTasks(), loadReviewTasks(reviewTaskPage)]);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "延期审批失败");
    } finally {
      setExtensionDecisionSubmitting(false);
    }
  };

  const openBillingTaskExtensionEvents = async (taskId: string) => {
    setExtensionEventsLoading(true);
    try {
      const result = await assetReviewApi.listBillingTaskExtensionEvents(projectId, taskId);
      setExtensionEvents(result.items);
      setExtensionEventsOpen(true);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "延期审计历史加载失败");
    } finally {
      setExtensionEventsLoading(false);
    }
  };

  const generateReviewTasks = async () => {
    setReviewTaskGenerating(true);
    try {
      const result = await assetReviewApi.generateBillingReviewTasks(projectId, undefined, selectedSlaTaskType);
      message.success(`复核任务生成完成：新增 ${result.created} 项，当前共 ${result.total} 项；应用 SLA ${result.sla_assigned ?? 0} 项`);
      await loadReviewTasks(1);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "生成复核任务失败");
    } finally {
      setReviewTaskGenerating(false);
    }
  };

  const bulkAssignReviewTasks = async () => {
    if (!selectedReviewTaskIds.length || bulkReviewAssignee === undefined) {
      message.warning("请选择复核任务和负责人");
      return;
    }
    setBulkReviewAssigning(true);
    try {
      const result = await assetReviewApi.bulkAssignBillingReviewTasks(
        projectId, selectedReviewTaskIds, bulkReviewAssignee, "任务中心批量分配",
      );
      message.success(`批量分配完成：更新 ${result.updated} 项，未变化 ${result.unchanged} 项`);
      setSelectedReviewTaskIds([]);
      await loadReviewTasks(reviewTaskPage);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "批量分配失败");
    } finally {
      setBulkReviewAssigning(false);
    }
  };

  const updateReviewTask = async (
    task: AssetReviewBillingReviewTask,
    body: { assigned_to?: number | null; status?: AssetReviewBillingReviewTask["status"]; comment?: string },
  ) => {
    try {
      await assetReviewApi.updateBillingReviewTask(projectId, task.task_id, body);
      message.success("复核任务已更新");
      await loadReviewTasks(reviewTaskPage);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "更新复核任务失败");
    }
  };

  const openReviewTaskDetail = async (task: AssetReviewBillingReviewTask) => {
    setExtensionDueAt("");
    setExtensionRationale("");
    setReviewTaskDetailLoading(true);
    try {
      const detail = await assetReviewApi.getBillingReviewTaskDetail(projectId, task.task_id);
      setReviewTaskEvidenceLoading(true);
      setReviewTaskNotesLoading(true);
      const [evidence, notes] = await Promise.all([
        assetReviewApi.listBillingReviewTaskEvidence(projectId, task.task_id),
        assetReviewApi.listBillingReviewTaskNotes(projectId, task.task_id),
      ]);
      setReviewTaskEvidence(evidence.items);
      setReviewTaskNotes(notes.items);
      setReviewTaskEvidenceLoading(false);
      setReviewTaskNotesLoading(false);
      setReviewTaskNoteContent("");
      setReviewTaskNoteParentId(undefined);
      setReviewTaskNoteEvidenceIds([]);
      setReviewTaskDetail(detail);
      setReviewTaskDetailOpen(true);
    } catch (error) {
      setReviewTaskEvidenceLoading(false);
      setReviewTaskNotesLoading(false);
      message.error(error instanceof Error ? error.message : "复核任务详情加载失败");
    } finally {
      setReviewTaskDetailLoading(false);
    }
  };

  const submitReviewTaskNote = async () => {
    if (!reviewTaskDetail || !reviewTaskNoteContent.trim()) {
      message.warning("请填写复核意见内容");
      return;
    }
    if (reviewTaskNoteType === "reply" && !reviewTaskNoteParentId) {
      message.warning("请选择要回复的意见");
      return;
    }
    setReviewTaskNoteSubmitting(true);
    try {
      await assetReviewApi.createBillingReviewTaskNote(projectId, reviewTaskDetail.task_id, {
        note_type: reviewTaskNoteType,
        content: reviewTaskNoteContent,
        parent_note_id: reviewTaskNoteType === "reply" ? reviewTaskNoteParentId : undefined,
        evidence_ids: reviewTaskNoteEvidenceIds,
      });
      const result = await assetReviewApi.listBillingReviewTaskNotes(projectId, reviewTaskDetail.task_id);
      setReviewTaskNotes(result.items);
      setReviewTaskNoteContent("");
      setReviewTaskNoteParentId(undefined);
      setReviewTaskNoteEvidenceIds([]);
      message.success("复核意见已追加留存");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "提交复核意见失败");
    } finally {
      setReviewTaskNoteSubmitting(false);
    }
  };

  const uploadReviewTaskEvidence = async (file: File, taskId: string) => {
    setReviewTaskEvidenceUploading(true);
    try {
      await assetReviewApi.uploadBillingReviewTaskEvidence(projectId, taskId, file, reviewTaskEvidenceDescription);
      const result = await assetReviewApi.listBillingReviewTaskEvidence(projectId, taskId);
      setReviewTaskEvidence(result.items);
      setReviewTaskEvidenceDescription("");
      message.success("复核证据已上传并留存 SHA-256 摘要");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "复核证据上传失败");
    } finally {
      setReviewTaskEvidenceUploading(false);
      setReviewTaskEvidenceLoading(false);
    }
  };

  const downloadReviewTaskEvidence = async (evidence: AssetReviewBillingReviewTaskEvidence) => {
    if (!reviewTaskDetail) return;
    try {
      const blob = await assetReviewApi.downloadBillingReviewTaskEvidence(projectId, reviewTaskDetail.task_id, evidence.evidence_id);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = evidence.filename;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "复核证据下载失败");
    }
  };

  const openReviewTaskHistory = async (task: AssetReviewBillingReviewTask) => {
    setReviewTaskHistoryLoading(true);
    try {
      const result = await assetReviewApi.listBillingReviewTaskEvents(projectId, task.task_id);
      setReviewTaskHistory(result.items);
      setReviewTaskHistoryOpen(true);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "任务历史加载失败");
    } finally {
      setReviewTaskHistoryLoading(false);
    }
  };

  const loadUnbilledInvocations = async (page = 1) => {
    setUnbilledLoading(true);
    try {
      const createdAfter = analyticsStartDate
        ? Math.floor(new Date(`${analyticsStartDate}T00:00:00`).getTime() / 1000)
        : undefined;
      const createdBefore = analyticsEndDate
        ? Math.floor((new Date(`${analyticsEndDate}T00:00:00`).getTime() + 86400000) / 1000)
        : undefined;
      const result = await assetReviewApi.listUnbilledModelInvocations(projectId, {
        modelRef: analyticsModel.trim() || undefined,
        createdAfter,
        createdBefore,
        limit: unbilledPageSize,
        offset: (page - 1) * unbilledPageSize,
      });
      setUnbilledItems(result.items);
      setUnbilledTotal(result.total);
      setUnbilledPage(page);
      setUnbilledOpen(true);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "平台侧未关联调用明细加载失败");
    } finally {
      setUnbilledLoading(false);
    }
  };

  const load = useCallback(async () => {
    setMappingLoading(true);
    try {
      const [mappingResult, importResult, batchResult] = await Promise.all([
        assetReviewApi.listBillingMappingProfiles(projectId, true).catch(() =>
          assetReviewApi.listBillingMappingProfiles(projectId),
        ),
        assetReviewApi.listBillingImports(projectId, 50, 0),
        assetReviewApi.listBillingImportBatches(projectId, 20, 0),
      ]);
      setMappings(mappingResult.items);
      setImports(importResult.items);
      setBillingBatches(batchResult.items);
      const nextMappingId = mappingResult.items.some((item) => item.mapping_id === selectedMapping)
        ? selectedMapping
        : mappingResult.items[0]?.mapping_id;
      setSelectedMapping(nextMappingId);
      if (nextMappingId) {
        const validationResult = await assetReviewApi.listBillingMappingValidations(
          projectId, nextMappingId, 20, 0,
        ).catch(() => ({ items: [], total: 0, limit: 20, offset: 0 }));
        setMappingValidations(validationResult.items);
      } else {
        setMappingValidations([]);
      }
    } catch (error) {
      message.error(error instanceof Error ? error.message : "账单导入配置加载失败");
    } finally {
      setMappingLoading(false);
    }
  }, [projectId, selectedMapping]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => { void loadReviewTasks(1, reviewTaskStatus); }, [loadReviewTasks, reviewTaskStatus]);

  const saveMapping = async () => {
    try {
      const fieldMap = JSON.parse(fieldMapText) as Record<string, string>;
      const result = await assetReviewApi.saveBillingMappingProfile(projectId, {
        provider_key: providerKey.trim(),
        model_provider_name: modelProviderName.trim(),
        mapping_version: mappingVersion.trim(),
        field_map: fieldMap,
        enabled: false,
      });
      message.success("映射版本已保存为待验证状态；验证通过后才能发布");
      await load();
      setSelectedMapping(result.mapping.mapping_id);
      await loadMappingValidations(result.mapping.mapping_id);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "字段映射 JSON 或配置无效");
    }
  };

  const stageImport = async () => {
    if (!selectedMapping) {
      message.warning("请先选择账单字段映射");
      return;
    }
    setImportLoading(true);
    try {
      const records = JSON.parse(recordsText) as Array<Record<string, unknown>>;
      if (!Array.isArray(records) || records.length === 0) {
        throw new Error("账单记录必须是非空 JSON 数组");
      }
      const result = await assetReviewApi.createBillingImport(projectId, {
        mapping_id: selectedMapping,
        source_filename: sourceFilename.trim() || "billing-records.json",
        records,
      });
      message.success(`账单已暂存：有效 ${result.import.valid_count} 条，无效 ${result.import.invalid_count} 条`);
      setActiveImportId(result.import.import_id);
      setLinePage(1);
      setLinesOpen(true);
      await Promise.all([load(), loadLines(result.import.import_id, 1)]);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "账单暂存失败");
    } finally {
      setImportLoading(false);
    }
  };

  const loadMappingValidations = async (mappingId: string) => {
    try {
      const result = await assetReviewApi.listBillingMappingValidations(projectId, mappingId, 20, 0);
      setMappingValidations(result.items);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "映射验证历史加载失败");
    }
  };

  const validateMappingFile = async () => {
    if (!selectedMapping || !billingFile) {
      message.warning("请选择待验证映射版本和样本账单文件");
      return;
    }
    setMappingValidationLoading(true);
    try {
      const selectedSheet = worksheetSelections[fileSelectionKey(billingFile)]
        || (billingFiles.length <= 1 ? sheetName.trim() : "");
      if ((worksheetOptions[fileSelectionKey(billingFile)] ?? []).length > 1 && !selectedSheet) {
        throw new Error("请先为该工作簿选择要验证的工作表");
      }
      const result = await assetReviewApi.validateBillingMappingProfile(
        projectId, selectedMapping, billingFile, selectedSheet || undefined,
      );
      const validation = result.validation;
      if (validation.validation_status === "passed") {
        message.success("全文件验证通过：" + validation.valid_count + " 条记录");
      } else {
        message.warning("全文件验证未通过：" + validation.invalid_count + " 条记录存在问题");
      }
      await loadMappingValidations(selectedMapping);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "映射全文件验证失败");
    } finally {
      setMappingValidationLoading(false);
    }
  };

  const publishMapping = async () => {
    if (!selectedMapping) return;
    setMappingPublishLoading(true);
    try {
      await assetReviewApi.publishBillingMappingProfile(projectId, selectedMapping);
      message.success("映射版本已发布并启用");
      await load();
      await loadMappingValidations(selectedMapping);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "映射版本发布失败");
    } finally {
      setMappingPublishLoading(false);
    }
  };

  const disableMapping = async () => {
    if (!selectedMapping) return;
    setMappingDisableLoading(true);
    try {
      await assetReviewApi.disableBillingMappingProfile(projectId, selectedMapping);
      message.success("字段映射版本已停用；历史导入批次不受影响");
      await load();
    } catch (error) {
      message.error(error instanceof Error ? error.message : "映射版本停用失败");
    } finally {
      setMappingDisableLoading(false);
    }
  };

  const previewFileMapping = async () => {
    if (!selectedMapping || !billingFile) {
      message.warning("请选择字段映射版本和账单文件");
      return;
    }
    setPreviewLoading(true);
    try {
      const selectedSheet = worksheetSelections[fileSelectionKey(billingFile)]
        || (billingFiles.length <= 1 ? sheetName.trim() : "");
      if ((worksheetOptions[fileSelectionKey(billingFile)] ?? []).length > 1 && !selectedSheet) {
        throw new Error("请先为该工作簿选择要预览的工作表");
      }
      const result = await assetReviewApi.previewBillingFileMapping(
        projectId, selectedMapping, billingFile, selectedSheet || undefined,
      );
      setMappingPreview(result);
      message.success("字段映射预览完成，尚未创建导入批次");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "字段映射预览失败");
    } finally {
      setPreviewLoading(false);
    }
  };

  const fileSelectionKey = (file: File) => `${file.name}:${file.size}:${file.lastModified}`;

  const stageFileImport = async () => {
    const files = billingFiles.length ? billingFiles : billingFile ? [billingFile] : [];
    if (!selectedMapping || files.length === 0) {
      message.warning("请选择字段映射版本和至少一个 CSV/XLSX 文件");
      return;
    }
    const selectedSheets = files.map((file) => {
      const key = fileSelectionKey(file);
      return worksheetSelections[key] || (files.length === 1 ? sheetName.trim() : "");
    });
    if (files.some((file, index) => {
      const options = worksheetOptions[fileSelectionKey(file)] ?? [];
      return options.length > 1 && !selectedSheets[index];
    })) {
      message.warning("请为每个多工作表工作簿选择工作表");
      return;
    }
    setImportLoading(true);
    const outcomes: Array<{
      filename: string;
      status: "succeeded" | "failed";
      parsed_record_count?: number;
      import_id?: string;
      error?: string;
    }> = [];
    let latestImportId: string | undefined;
    let batchId: string | undefined;
    try {
      const created = await assetReviewApi.createBillingImportBatch(
        projectId,
        selectedMapping,
        files.map((file, index) => ({
          source_filename: file.name,
          source_sheet_name: selectedSheets[index],
        })),
      );
      batchId = created.batch.batch_id;
      setBillingBatches((current) => [created.batch, ...current.filter((item) => item.batch_id !== batchId)]);
      for (let index = 0; index < files.length; index += 1) {
        const file = files[index];
        const batchItem = created.batch.items[index];
        try {
          const result = await assetReviewApi.createBillingFileImport(
            projectId, selectedMapping, file, selectedSheets[index] || undefined,
            batchId, batchItem.batch_item_id,
          );
          latestImportId = result.import.import_id;
          outcomes.push({
            filename: file.name,
            status: "succeeded",
            parsed_record_count: result.parsed_record_count,
            import_id: result.import.import_id,
          });
        } catch (error) {
          outcomes.push({
            filename: file.name,
            status: "failed",
            error: error instanceof Error ? error.message : "文件导入失败",
          });
        }
        setFileBatchResults([...outcomes]);
        const refreshed = await assetReviewApi.getBillingImportBatch(projectId, batchId);
        setBillingBatches((current) => [
          refreshed.batch,
          ...current.filter((item) => item.batch_id !== batchId),
        ]);
      }
      const succeeded = outcomes.filter((item) => item.status === "succeeded");
      const failed = outcomes.length - succeeded.length;
      if (succeeded.length) {
        message.success(`批量处理完成：成功 ${succeeded.length} 个文件，失败 ${failed} 个文件`);
        if (latestImportId) {
          setActiveImportId(latestImportId);
          setLinePage(1);
          setLinesOpen(true);
        }
        await load();
        if (latestImportId) await loadLines(latestImportId, 1);
      } else {
        message.error(`所有 ${failed} 个文件均未导入成功，请查看逐文件错误信息`);
        await load();
      }
      setBillingFile(undefined);
      setBillingFiles([]);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "创建批量导入任务失败");
    } finally {
      setImportLoading(false);
    }
  };

  const retryBatchItem = async (
    batch: AssetReviewBillingImportBatch,
    item: AssetReviewBillingImportBatch["items"][number],
  ) => {
    const files = billingFiles.length ? billingFiles : billingFile ? [billingFile] : [];
    const file = files.find((candidate) => candidate.name === item.source_filename);
    if (!file) {
      message.warning(`请先选择原文件：${item.source_filename}`);
      return;
    }
    const key = fileSelectionKey(file);
    const selectedSheet = worksheetSelections[key] || "";
    if (selectedSheet !== item.source_sheet_name) {
      message.warning(`请为文件选择原任务工作表：${item.source_sheet_name || "默认工作表"}`);
      return;
    }
    setImportLoading(true);
    try {
      if (item.status === "failed") {
        await assetReviewApi.retryBillingImportBatchItem(
          projectId, batch.batch_id, item.batch_item_id,
        );
      } else if (item.status !== "pending") {
        message.warning("只有失败或待处理文件可以重新上传");
        return;
      }
      await assetReviewApi.createBillingFileImport(
        projectId, batch.mapping_id, file, item.source_sheet_name || undefined,
        batch.batch_id, item.batch_item_id,
      );
      message.success(`文件重新处理成功：${item.source_filename}`);
      await load();
    } catch (error) {
      message.error(error instanceof Error ? error.message : "文件重新处理失败");
      await load();
    } finally {
      setImportLoading(false);
    }
  };

  const recoverStaleBatchItems = async (batchId?: string) => {
    setImportLoading(true);
    try {
      const result = await assetReviewApi.recoverStaleBillingImportBatchItems(
        projectId, { staleAfterSeconds: 900, batchId },
      );
      message.success(`已恢复 ${result.recovered_count} 个超时处理项；请重新选择原文件继续上传`);
      await load();
    } catch (error) {
      message.error(error instanceof Error ? error.message : "恢复超时任务失败");
    } finally {
      setImportLoading(false);
    }
  };

  const loadLines = async (
    importId: string, page = 1,
    matchStatus: AssetReviewBillingImportLine["match_status"] | undefined = lineMatchStatus,
  ) => {
    setLinesLoading(true);
    try {
      const result = await assetReviewApi.listBillingImportLines(projectId, importId, {
        matchStatus,
        limit: linePageSize,
        offset: (page - 1) * linePageSize,
      });
      setLinePage(page);
      setLines(result.items);
      setLineTotal(result.total);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "账单明细加载失败");
    } finally {
      setLinesLoading(false);
    }
  };

  const loadMappingHistory = async (mappingId: string) => {
    setMappingHistoryLoading(true);
    try {
      const result = await assetReviewApi.listBillingMappingProfileEvents(projectId, mappingId, 100, 0);
      setMappingEvents(result.items);
      setMappingHistoryOpen(true);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "字段映射生命周期历史加载失败");
    } finally {
      setMappingHistoryLoading(false);
    }
  };

  const loadBillingHistory = async (importId: string, lineId: string) => {
    setHistoryLoading(true);
    try {
      const result = await assetReviewApi.listBillingReconciliationEvents(projectId, importId, {
        lineId, limit: 100, offset: 0,
      });
      setHistoryEvents(result.items);
      setHistoryOpen(true);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "对账审计历史加载失败");
    } finally {
      setHistoryLoading(false);
    }
  };

  const lineColumns: ColumnsType<AssetReviewBillingImportLine> = [
    { title: "账单记录键", dataIndex: "external_record_key", key: "external_record_key", ellipsis: true },
    { title: "模型", dataIndex: "model_ref", key: "model_ref", ellipsis: true },
    { title: "操作", dataIndex: "operation", key: "operation" },
    { title: "发生时间", dataIndex: "occurred_at", key: "occurred_at", render: (value?: number) => value ? new Date(value * 1000).toLocaleString() : "—" },
    { title: "金额", key: "amount", render: (_, row) => row.amount != null ? `${row.currency ?? ""} ${row.amount}` : "—" },
    {
      title: "校验",
      key: "validation",
      render: (_, row) => row.validation_errors.length
        ? <Tag color="error">{row.validation_errors.length} 项错误</Tag>
        : <Tag color="success">通过</Tag>,
    },
    { title: "匹配状态", dataIndex: "match_status", key: "match_status", render: (value: string) => <Tag>{value}</Tag> },
    {
      title: "审计历史",
      key: "history",
      render: (_, row) => <Button size="small" loading={historyLoading} onClick={() => {
        if (activeImportId) void loadBillingHistory(activeImportId, row.line_id);
      }}>查看事件</Button>,
    },
    {
      title: "人工复核",
      key: "review",
      render: (_, row) => row.match_status === "pending" || row.match_status === "ignored"
        ? "—"
        : <Button size="small" onClick={() => {
            setReviewLine(row);
            setReviewDecision("confirm");
            setReviewRationale("");
            setReviewInvocationId(
              String((row.discrepancy.candidate_invocation_ids as string[] | undefined)?.[0] ?? row.matched_invocation_id ?? ""),
            );
          }}>复核</Button>,
    },
  ];

  const exportBillingImport = async (
    row: AssetReviewBillingImport,
    exportType: "raw" | "normalized" | "reconciliation",
  ) => {
    try {
      const blob = await assetReviewApi.exportBillingImport(projectId, row.import_id, exportType);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `billing-${exportType}-${row.import_id}.csv`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      message.success("账单 CSV 导出已开始");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "账单导出失败");
    }
  };

  const importColumns: ColumnsType<AssetReviewBillingImport> = [
    { title: "供应商标识", dataIndex: "provider_key", key: "provider_key" },
    { title: "映射版本", dataIndex: "mapping_version", key: "mapping_version" },
    { title: "来源文件", dataIndex: "source_filename", key: "source_filename", ellipsis: true },
    { title: "记录数", dataIndex: "record_count", key: "record_count", align: "right" },
    { title: "有效 / 无效", key: "validity", align: "right", render: (_, row) => `${row.valid_count} / ${row.invalid_count}` },
    { title: "状态", dataIndex: "status", key: "status", render: (value: string) => <Tag>{value}</Tag> },
    {
      title: "操作",
      key: "action",
      render: (_, row) => (
        <Space size="small">
          <Button size="small" onClick={() => {
            setActiveImportId(row.import_id);
            setLinePage(1);
            setLinesOpen(true);
            void loadLines(row.import_id, 1);
          }}>查看明细</Button>
          <Select
            size="small"
            placeholder="导出 CSV"
            style={{ width: 130 }}
            options={[
              { value: "raw", label: "导出原始账单" },
              { value: "normalized", label: "导出标准化数据" },
              { value: "reconciliation", label: "导出对账结果" },
            ]}
            onChange={(value: "raw" | "normalized" | "reconciliation") => void exportBillingImport(row, value)}
          />
          <Button size="small" type="primary" disabled={row.status !== "staged"} onClick={async () => {
            try {
              const result = await assetReviewApi.reconcileBillingImport(projectId, row.import_id);
              message.success(`对账完成：匹配 ${result.counts.matched}，歧义 ${result.counts.ambiguous}，未匹配 ${result.counts.unmatched}，不一致 ${result.counts.mismatch}`);
              setActiveImportId(row.import_id);
              setLinePage(1);
              setLinesOpen(true);
              await Promise.all([load(), loadLines(row.import_id, 1)]);
            } catch (error) {
              message.error(error instanceof Error ? error.message : "账单自动对账失败");
            }
          }}>执行对账</Button>
        </Space>
      ),
    },
  ];

  return (
    <>
      <Card
        title="账单统计与差异分析"
        style={{ marginBottom: 16 }}
        extra={<Button icon={<RefreshCw size={14} />} loading={analyticsLoading} onClick={() => void loadBillingAnalytics()}>刷新统计</Button>}
      >
        <Space wrap style={{ display: "flex", marginBottom: 12 }}>
          <Input placeholder="供应商标识" value={analyticsProvider} onChange={(event) => setAnalyticsProvider(event.target.value)} style={{ width: 180 }} allowClear />
          <Input placeholder="模型引用" value={analyticsModel} onChange={(event) => setAnalyticsModel(event.target.value)} style={{ width: 200 }} allowClear />
          <Input placeholder="币种（如 USD）" value={analyticsCurrency} onChange={(event) => setAnalyticsCurrency(event.target.value)} style={{ width: 140 }} allowClear />
          <Select allowClear placeholder="匹配状态" value={analyticsStatus} onChange={setAnalyticsStatus} style={{ width: 150 }} options={[
            { value: "pending", label: "待匹配" }, { value: "matched", label: "已匹配" },
            { value: "ambiguous", label: "多候选" }, { value: "unmatched", label: "未匹配" },
            { value: "mismatch", label: "存在差异" }, { value: "ignored", label: "已忽略" },
          ]} />
          <Input type="date" aria-label="开始日期" value={analyticsStartDate} onChange={(event) => setAnalyticsStartDate(event.target.value)} style={{ width: 150 }} />
          <Input type="date" aria-label="结束日期" value={analyticsEndDate} onChange={(event) => setAnalyticsEndDate(event.target.value)} style={{ width: 150 }} />
          <Button type="primary" loading={analyticsLoading} onClick={() => void loadBillingAnalytics()}>应用筛选</Button>
          <Button onClick={() => {
            setAnalyticsProvider(""); setAnalyticsModel(""); setAnalyticsCurrency("");
            setAnalyticsStatus(undefined); setAnalyticsStartDate(""); setAnalyticsEndDate("");
          }}>清除筛选</Button>
        </Space>
        <Row gutter={[12, 12]}>
          <Col xs={12} md={6}><Statistic title="账单记录" value={billingAnalytics?.total_lines ?? 0} /></Col>
          <Col xs={12} md={6}><Statistic title="待处理 / 未匹配 / 多候选" value={billingAnalytics?.billing_only_line_count ?? 0} /></Col>
          <Col xs={12} md={6}><Card size="small"><Button type="link" style={{ padding: 0 }} onClick={() => void loadUnbilledInvocations(1)}>平台侧未关联调用明细</Button><Statistic value={billingAnalytics?.platform_only_invocation_count ?? 0} /></Card></Col>
          <Col xs={12} md={6}><Statistic title="存在差异" value={billingAnalytics?.match_status_counts.mismatch ?? 0} /></Col>
        </Row>
        <Alert type="info" showIcon style={{ margin: "12px 0" }} message="金额按币种独立统计；仅估算状态有效且币种一致的成本参与比较。缺失成本与缺失 Token 不按零处理。平台侧未关联调用数为项目级指标，不等同于当前供应商账单漏单数。" />
        <Typography.Text strong>各币种金额汇总</Typography.Text>
        <Table rowKey="currency" size="small" style={{ marginTop: 8 }} loading={analyticsLoading} pagination={false}
          dataSource={billingAnalytics?.by_currency ?? []} columns={[
            { title: "币种", dataIndex: "currency", key: "currency" },
            { title: "账单金额", dataIndex: "billed_amount", key: "billed_amount", align: "right" },
            { title: "账单记录数", dataIndex: "billed_line_count", key: "billed_line_count", align: "right" },
            { title: "可比较估算成本", dataIndex: "comparable_estimated_cost", key: "comparable_estimated_cost", align: "right" },
            { title: "金额差额（账单－估算）", dataIndex: "amount_delta", key: "amount_delta", align: "right" },
            { title: "可比较记录数", dataIndex: "amount_comparison_count", key: "amount_comparison_count", align: "right" },
          ]} locale={{ emptyText: <Empty description="暂无可统计的账单记录" /> }} />
        <Typography.Text strong>供应商 / 模型 / 币种差异明细</Typography.Text>
        <Table rowKey={(row) => `${row.provider_key}:${row.model_ref}:${row.currency}`} size="small" style={{ marginTop: 8 }}
          loading={analyticsLoading} pagination={{ pageSize: 8 }} scroll={{ x: 1250 }}
          dataSource={billingAnalytics?.by_provider_model_currency ?? []} columns={[
            { title: "供应商", dataIndex: "provider_key", key: "provider_key", ellipsis: true },
            { title: "模型", dataIndex: "model_ref", key: "model_ref", ellipsis: true },
            { title: "币种", dataIndex: "currency", key: "currency" },
            { title: "记录数", dataIndex: "line_count", key: "line_count", align: "right" },
            { title: "账单金额", dataIndex: "billed_amount", key: "billed_amount", align: "right" },
            { title: "估算成本", dataIndex: "comparable_estimated_cost", key: "comparable_estimated_cost", align: "right" },
            { title: "金额差额", dataIndex: "amount_delta", key: "amount_delta", align: "right" },
            { title: "差额比较数", dataIndex: "amount_comparison_count", key: "amount_comparison_count", align: "right" },
            { title: "成本不可用", dataIndex: "cost_unavailable_count", key: "cost_unavailable_count", align: "right" },
            { title: "币种不一致", dataIndex: "currency_mismatch_count", key: "currency_mismatch_count", align: "right" },
            { title: "Input Token 差额", dataIndex: "input_token_delta", key: "input_token_delta", align: "right" },
            { title: "Output Token 差额", dataIndex: "output_token_delta", key: "output_token_delta", align: "right" },
            { title: "Token 不可比较", dataIndex: "token_unavailable_count", key: "token_unavailable_count", align: "right" },
          ]} locale={{ emptyText: <Empty description="当前筛选条件下暂无差异明细" /> }} />
        <Typography.Text strong>匹配状态与差异原因</Typography.Text>
        <Row gutter={[8, 8]} style={{ marginTop: 8 }}>
          {Object.entries(billingAnalytics?.match_status_counts ?? {}).map(([status, count]) => <Col key={status}><Tag>{status}：{count}</Tag></Col>)}
          {Object.entries(billingAnalytics?.discrepancy_reason_counts ?? {}).map(([reason, count]) => <Col key={reason}><Tag color="warning">{reason}：{count}</Tag></Col>)}
        </Row>
      </Card>
      <Card
        title="账单人工复核任务中心"
        style={{ marginBottom: 16 }}
        extra={
          <Space>
            <Select
              allowClear
              placeholder="全部任务状态"
              style={{ width: 150 }}
              value={reviewTaskStatus}
              onChange={(value) => {
                setReviewTaskStatus(value);
              }}
              options={[
                { value: "open", label: "待分配" },
                { value: "assigned", label: "已分配" },
                { value: "in_progress", label: "处理中" },
                { value: "completed", label: "已完成" },
                { value: "cancelled", label: "已取消" },
              ]}
            />
            <Select
              allowClear
              showSearch
              optionFilterProp="label"
              placeholder="批量分配负责人"
              style={{ width: 180 }}
              value={bulkReviewAssignee}
              onChange={setBulkReviewAssignee}
              options={reviewTaskMembers.map((member) => ({
                value: member.user_id,
                label: member.display_name || member.username || String(member.user_id),
              }))}
            />
            <Button
              onClick={() => void bulkAssignReviewTasks()}
              disabled={!selectedReviewTaskIds.length || bulkReviewAssignee === undefined}
              loading={bulkReviewAssigning}
            >
              批量分配（{selectedReviewTaskIds.length}）
            </Button>
            <Button onClick={() => void loadReviewTasks(reviewTaskPage)} loading={reviewTaskLoading}>刷新</Button>
            <Button type="primary" onClick={() => void generateReviewTasks()} loading={reviewTaskGenerating}>
              生成/补充复核任务
            </Button>
          </Space>
        }
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="任务按项目内多候选、未匹配和存在差异的账单行幂等生成。完成任务前，必须先在账单明细中完成确认匹配或驳回操作；任务状态历史独立追加保存。"
        />
        <Card size="small" title="项目 SLA 策略与逾期任务" style={{ marginBottom: 12 }}>
          <Space wrap style={{ display: "flex", marginBottom: 10 }}>
            <Input
              value={slaTaskType}
              onChange={(event) => setSlaTaskType(event.target.value)}
              placeholder="自定义任务类型编码"
              maxLength={128}
              style={{ width: 220 }}
            />
            <InputNumber
              min={1}
              precision={0}
              value={slaDurationSeconds}
              onChange={(value) => setSlaDurationSeconds(value)}
              placeholder="处理时长（秒）"
              style={{ width: 170 }}
            />
            <Button type="primary" onClick={() => void saveBillingSlaPolicy()} loading={slaSaving}>
              保存/更新 SLA 策略
            </Button>
            <Select
              allowClear
              value={selectedSlaTaskType}
              onChange={setSelectedSlaTaskType}
              placeholder="生成任务时应用 SLA（可选）"
              style={{ minWidth: 240 }}
              options={slaPolicies.filter((item) => item.enabled).map((item) => ({
                value: item.task_type,
                label: `${item.task_type} · ${item.duration_seconds} 秒`,
              }))}
            />
            <Button onClick={() => void loadBillingSlaPolicies()}>刷新策略</Button>
            <Button onClick={() => void loadOverdueBillingTasks()} loading={overdueLoading}>查询逾期任务</Button>
          </Space>
          <Table<AssetReviewBillingSlaPolicy>
            rowKey="policy_id"
            size="small"
            pagination={false}
            dataSource={slaPolicies}
            columns={[
              { title: "任务类型", dataIndex: "task_type", key: "task_type" },
              { title: "处理时长（秒）", dataIndex: "duration_seconds", key: "duration_seconds" },
              { title: "状态", dataIndex: "enabled", key: "enabled", render: (value: boolean) => <Tag color={value ? "success" : "default"}>{value ? "启用" : "停用"}</Tag> },
              { title: "版本更新时间", dataIndex: "updated_at", key: "updated_at", render: (value: number) => new Date(value * 1000).toLocaleString() },
            ]}
            locale={{ emptyText: <Empty description="尚未配置 SLA；不配置时任务不设置截止时间" /> }}
          />
          <Divider />
          <Typography.Text strong>SLA 运营统计</Typography.Text>
          <Space wrap style={{ display: "flex", margin: "10px 0" }}>
            <Select
              allowClear
              showSearch
              optionFilterProp="label"
              placeholder="全部任务类型"
              value={slaSummaryTaskType}
              onChange={setSlaSummaryTaskType}
              style={{ width: 180 }}
              options={[...new Set(slaPolicies.map((policy) => policy.task_type))].map((value) => ({ value, label: value }))}
            />
            <Select
              allowClear
              showSearch
              optionFilterProp="label"
              placeholder="全部负责人"
              value={slaSummaryAssignee}
              onChange={setSlaSummaryAssignee}
              style={{ width: 180 }}
              options={reviewTaskMembers.map((member) => ({ value: member.user_id, label: member.display_name || member.username || String(member.user_id) }))}
            />
            <Input type="date" aria-label="SLA 统计开始日期" value={slaSummaryStartDate} onChange={(event) => setSlaSummaryStartDate(event.target.value)} style={{ width: 155 }} />
            <Input type="date" aria-label="SLA 统计结束日期" value={slaSummaryEndDate} onChange={(event) => setSlaSummaryEndDate(event.target.value)} style={{ width: 155 }} />
            <Button type="primary" loading={slaSummaryLoading} onClick={() => {
              const createdAfter = slaSummaryStartDate ? Math.floor(new Date(`${slaSummaryStartDate}T00:00:00`).getTime() / 1000) : undefined;
              const createdBefore = slaSummaryEndDate ? Math.floor(new Date(`${slaSummaryEndDate}T23:59:59`).getTime() / 1000) : undefined;
              void loadBillingSlaSummary({ taskType: slaSummaryTaskType, assignedTo: slaSummaryAssignee, createdAfter, createdBefore });
            }}>应用筛选</Button>
            <Button onClick={() => {
              setSlaSummaryTaskType(undefined); setSlaSummaryAssignee(undefined);
              setSlaSummaryStartDate(""); setSlaSummaryEndDate("");
              void loadBillingSlaSummary();
            }}>清除筛选</Button>
          </Space>
          <Row gutter={[12, 12]}>
            <Col xs={12} md={6}><Statistic title="复核任务" value={slaSummary?.overall.total_tasks ?? 0} /></Col>
            <Col xs={12} md={6}><Statistic title="已配置 SLA" value={slaSummary?.overall.sla_tasks ?? 0} /></Col>
            <Col xs={12} md={6}><Statistic title="当前逾期" value={slaSummary?.overall.active_overdue ?? 0} /></Col>
            <Col xs={12} md={6}><Statistic title="任务完成率" value={slaSummary?.overall.completion_rate == null ? "—" : slaSummary.overall.completion_rate * 100} precision={1} suffix={slaSummary?.overall.completion_rate == null ? "" : "%"} /></Col>
            <Col xs={12} md={6}><Statistic title="按时完成率（SLA）" value={slaSummary?.overall.on_time_rate == null ? "—" : slaSummary.overall.on_time_rate * 100} precision={1} suffix={slaSummary?.overall.on_time_rate == null ? "" : "%"} /></Col>
            <Col xs={12} md={6}><Statistic title="平均处理时长" value={slaSummary?.overall.average_processing_seconds == null ? "—" : Math.round(slaSummary.overall.average_processing_seconds / 60)} suffix={slaSummary?.overall.average_processing_seconds == null ? "" : "分钟"} /></Col>
            <Col xs={12} md={6}><Statistic title="已逾期完成平均时长" value={slaSummary?.overall.average_lateness_seconds == null ? "—" : Math.round(slaSummary.overall.average_lateness_seconds / 60)} suffix={slaSummary?.overall.average_lateness_seconds == null ? "" : "分钟"} /></Col>
            <Col xs={12} md={6}><Statistic title="当前逾期平均时长" value={slaSummary?.overall.average_active_overdue_seconds == null ? "—" : Math.round(slaSummary.overall.average_active_overdue_seconds / 60)} suffix={slaSummary?.overall.average_active_overdue_seconds == null ? "" : "分钟"} /></Col>
          </Row>
          <Alert
            type="info"
            showIcon
            style={{ margin: "10px 0" }}
            message="统计口径：按任务创建时间筛选；按时完成率仅以已配置 SLA 且已完成的任务为分母；未配置 SLA 的任务不参与按时率。平均处理时长按已完成任务计算，当前逾期与已逾期完成分别统计。"
          />
          <Typography.Text strong>按任务类型统计</Typography.Text>
          <Table
            rowKey="key"
            size="small"
            loading={slaSummaryLoading}
            pagination={{ pageSize: 5 }}
            dataSource={slaSummary?.by_task_type ?? []}
            columns={[
              { title: "任务类型", dataIndex: "key", key: "key" },
              { title: "任务数", dataIndex: "total_tasks", key: "total_tasks" },
              { title: "已完成", dataIndex: "completed_tasks", key: "completed_tasks" },
              { title: "按时 / 逾期完成", key: "completion", render: (_, row) => `${row.completed_on_time} / ${row.completed_late}` },
              { title: "当前逾期", dataIndex: "active_overdue", key: "active_overdue" },
              { title: "按时率", dataIndex: "on_time_rate", key: "on_time_rate", render: (value: number | null) => value == null ? "—" : `${(value * 100).toFixed(1)}%` },
              { title: "平均处理（秒）", dataIndex: "average_processing_seconds", key: "average_processing_seconds", render: (value: number | null) => value == null ? "—" : value },
              { title: "平均逾期（秒）", dataIndex: "average_lateness_seconds", key: "average_lateness_seconds", render: (value: number | null) => value == null ? "—" : value },
            ]}
            locale={{ emptyText: <Empty description="当前筛选条件下暂无 SLA 任务数据" /> }}
          />
          <Typography.Text strong>按负责人统计</Typography.Text>
          <Table
            rowKey="key"
            size="small"
            loading={slaSummaryLoading}
            pagination={{ pageSize: 5 }}
            dataSource={slaSummary?.by_assignee ?? []}
            columns={[
              { title: "负责人", dataIndex: "label", key: "label" },
              { title: "任务数", dataIndex: "total_tasks", key: "total_tasks" },
              { title: "已完成", dataIndex: "completed_tasks", key: "completed_tasks" },
              { title: "按时 / 逾期完成", key: "completion", render: (_, row) => `${row.completed_on_time} / ${row.completed_late}` },
              { title: "当前逾期", dataIndex: "active_overdue", key: "active_overdue" },
              { title: "按时率", dataIndex: "on_time_rate", key: "on_time_rate", render: (value: number | null) => value == null ? "—" : `${(value * 100).toFixed(1)}%` },
            ]}
            locale={{ emptyText: <Empty description="当前筛选条件下暂无负责人统计数据" /> }}
          />
          {overdueTasks.length > 0 && (
            <Table<AssetReviewBillingOverdueTask>
              rowKey="task_id"
              size="small"
              style={{ marginTop: 12 }}
              pagination={{ pageSize: 5 }}
              dataSource={overdueTasks}
              columns={[
                { title: "任务 ID", dataIndex: "task_id", key: "task_id", ellipsis: true },
                { title: "任务类型", dataIndex: "task_type", key: "task_type" },
                { title: "负责人", dataIndex: "assignee_username", key: "assignee_username", render: (value?: string) => value || "未分配" },
                { title: "逾期时长（秒）", dataIndex: "overdue_seconds", key: "overdue_seconds" },
                { title: "截止时间", dataIndex: "due_at", key: "due_at", render: (value: number) => new Date(value * 1000).toLocaleString() },
              ]}
            />
          )}
          <BillingSlaNotificationPanel projectId={projectId} />
          <Divider />
          <Space wrap style={{ display: "flex", justifyContent: "space-between", marginBottom: 10 }}>
            <Typography.Text strong>延期申请与审批</Typography.Text>
            <Space wrap>
              <Select
                allowClear
                value={extensionRequestStatus}
                onChange={(value) => setExtensionRequestStatus(value)}
                placeholder="全部状态"
                style={{ width: 150 }}
                options={[
                  { value: "pending", label: "待审批" },
                  { value: "approved", label: "已批准" },
                  { value: "rejected", label: "已驳回" },
                ]}
              />
              <Button size="small" onClick={() => void loadBillingTaskExtensionRequests()} loading={extensionRequestsLoading}>刷新申请</Button>
            </Space>
          </Space>
          <Table<AssetReviewBillingTaskExtensionRequest>
            rowKey="request_id"
            size="small"
            loading={extensionRequestsLoading}
            dataSource={extensionRequests}
            pagination={{ pageSize: 5 }}
            scroll={{ x: 900 }}
            columns={[
              { title: "任务 ID", dataIndex: "task_id", key: "task_id", ellipsis: true },
              { title: "申请人", dataIndex: "requested_by", key: "requested_by" },
              { title: "原截止时间", dataIndex: "current_due_at", key: "current_due_at", render: (value?: number | null) => value ? new Date(value * 1000).toLocaleString() : "—" },
              { title: "申请截止时间", dataIndex: "requested_due_at", key: "requested_due_at", render: (value: number) => new Date(value * 1000).toLocaleString() },
              { title: "申请理由", dataIndex: "rationale", key: "rationale", ellipsis: true },
              { title: "状态", dataIndex: "status", key: "status", render: (value: string) => <Tag color={value === "approved" ? "success" : value === "rejected" ? "error" : "processing"}>{value === "pending" ? "待审批" : value === "approved" ? "已批准" : "已驳回"}</Tag> },
              { title: "审批意见", dataIndex: "decision_comment", key: "decision_comment", ellipsis: true, render: (value: string) => value || "—" },
              {
                title: "操作", key: "actions",
                render: (_, item) => item.status === "pending" ? (
                  <Space>
                    <Button size="small" type="primary" onClick={() => { setExtensionDecisionTarget(item); setExtensionDecision("approved"); }}>批准</Button>
                    <Button size="small" danger onClick={() => { setExtensionDecisionTarget(item); setExtensionDecision("rejected"); }}>驳回</Button>
                  </Space>
                ) : "—",
              },
            ]}
            locale={{ emptyText: <Empty description="暂无符合筛选条件的延期申请" /> }}
          />
        </Card>
        <Table<AssetReviewBillingReviewTask>
          rowKey="task_id"
          size="small"
          loading={reviewTaskLoading}
          dataSource={reviewTasks}
          rowSelection={{
            selectedRowKeys: selectedReviewTaskIds,
            onChange: (keys) => setSelectedReviewTaskIds(keys.map(String)),
            getCheckboxProps: (task) => ({
              disabled: task.status === "completed" || task.status === "cancelled",
            }),
          }}
          pagination={{
            current: reviewTaskPage, pageSize: reviewTaskPageSize, total: reviewTaskTotal,
            showSizeChanger: false,
            onChange: (page) => void loadReviewTasks(page),
          }}
          scroll={{ x: 1250 }}
          columns={[
            { title: "账单来源", dataIndex: "source_filename", key: "source_filename", ellipsis: true },
            { title: "记录标识", dataIndex: "external_record_key", key: "external_record_key", ellipsis: true },
            { title: "模型", dataIndex: "model_ref", key: "model_ref", ellipsis: true },
            { title: "差异状态", dataIndex: "match_status", key: "match_status", render: (value: string) => <Tag color={value === "matched" || value === "ignored" ? "success" : "warning"}>{value}</Tag> },
            { title: "任务状态", dataIndex: "status", key: "status", render: (value: string) => <Tag>{value}</Tag> },
            { title: "任务类型", dataIndex: "task_type", key: "task_type", render: (value?: string) => value || "未配置 SLA" },
            { title: "截止时间", dataIndex: "due_at", key: "due_at", render: (value?: number | null) => value ? new Date(value * 1000).toLocaleString() : "—" },
            {
              title: "负责人", key: "assignee",
              render: (_, task) => (
                <Select
                  allowClear
                  showSearch
                  optionFilterProp="label"
                  style={{ minWidth: 160 }}
                  placeholder="分配项目成员"
                  value={task.assigned_to ?? undefined}
                  options={reviewTaskMembers.map((member) => ({
                    value: member.user_id,
                    label: member.display_name || member.username || String(member.user_id),
                  }))}
                  onChange={(value) => void updateReviewTask(task, { assigned_to: value ?? null })}
                  disabled={task.status === "completed" || task.status === "cancelled"}
                />
              ),
            },
            {
              title: "操作", key: "actions",
              render: (_, task) => (
                <Space wrap>
                  {task.match_status !== "matched" && task.match_status !== "ignored" && (
                    <Button size="small" onClick={async () => {
                      setActiveImportId(task.import_id);
                      setLineMatchStatus(undefined);
                      await loadLines(task.import_id, 1, undefined);
                      setLinesOpen(true);
                    }}>打开账单明细</Button>
                  )}
                  {task.match_status === "matched" || task.match_status === "ignored" ? (
                    task.status !== "completed" && task.status !== "cancelled" ? (
                      <Button size="small" type="primary" onClick={() => void updateReviewTask(task, { status: "completed", comment: "账单行人工复核已完成" })}>完成任务</Button>
                    ) : null
                  ) : null}
                  {task.status === "assigned" && (
                    <Button size="small" onClick={() => void updateReviewTask(task, { status: "in_progress" })}>开始处理</Button>
                  )}
                  <Button size="small" onClick={() => void openReviewTaskDetail(task)} loading={reviewTaskDetailLoading}>详情</Button>
                  <Button size="small" onClick={() => void openReviewTaskHistory(task)}>历史</Button>
                </Space>
              ),
            },
          ]}
          locale={{ emptyText: <Empty description="暂无复核任务，可生成/补充任务" /> }}
        />
      </Card>
      <Card
        title="供应商账单导入与字段映射"
        style={{ marginBottom: 16 }}
        extra={<Button icon={<RefreshCw size={14} />} onClick={() => void load()} loading={mappingLoading}>刷新</Button>}
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="自动对账仅使用精确供应商请求 ID，并校验模型供应商、模型、操作和可用 Token。多候选进入歧义，缺少 ID 不猜测；成本比较仅在估算成本和币种可比时执行。匹配结果不是财务确认或入账。"
        />
        <Typography.Text strong>配置供应商字段映射</Typography.Text>
        <Space wrap style={{ display: "flex", margin: "8px 0 12px" }}>
          <Input placeholder="账单供应商标识（自定义）" value={providerKey} onChange={(event) => setProviderKey(event.target.value)} style={{ width: 220 }} />
          <Input placeholder="模型供应商名称（需与平台模型供应商配置一致）" value={modelProviderName} onChange={(event) => setModelProviderName(event.target.value)} style={{ width: 300 }} />
          <Input placeholder="映射版本" value={mappingVersion} onChange={(event) => setMappingVersion(event.target.value)} style={{ width: 160 }} />
          <Button onClick={() => void saveMapping()} disabled={!providerKey.trim() || !mappingVersion.trim() || !fieldMapText.trim()}>保存映射版本</Button>
        </Space>
        <TextArea
          value={fieldMapText}
          onChange={(event) => setFieldMapText(event.target.value)}
          rows={4}
          placeholder={'JSON 字段映射示例：{"external_record_key":"record.id","model_ref":"model","operation":"usage.operation","occurred_at":"timestamp","currency":"billing.currency","amount":"billing.amount"}'}
        />
        <Card size="small" title="字段映射版本" style={{ marginTop: 12 }}>
          <Table
            rowKey="mapping_id"
            size="small"
            dataSource={mappings}
            loading={mappingLoading}
            pagination={false}
            columns={[
              { title: "账单供应商", dataIndex: "provider_key", key: "provider_key" },
              { title: "模型供应商", dataIndex: "model_provider_name", key: "model_provider_name", render: (value?: string) => value || "—" },
              { title: "映射版本", dataIndex: "mapping_version", key: "mapping_version" },
              { title: "状态", dataIndex: "enabled", key: "enabled", render: (value: boolean) => <Tag color={value ? "success" : "default"}>{value ? "启用" : "停用"}</Tag> },
              { title: "生命周期", key: "history", render: (_, row) => <Button size="small" loading={mappingHistoryLoading} onClick={() => void loadMappingHistory(row.mapping_id)}>查看历史</Button> },
            ]}
            locale={{ emptyText: <Empty description="暂无字段映射版本" /> }}
          />
        </Card>
        <Typography.Text strong style={{ display: "block", marginTop: 16 }}>暂存账单记录</Typography.Text>
        <Space wrap style={{ display: "flex", margin: "8px 0 12px" }}>
          <Select
            placeholder="选择字段映射版本"
            style={{ minWidth: 280 }}
            value={selectedMapping}
            onChange={(value) => {
              setSelectedMapping(value);
              setMappingValidations([]);
              void loadMappingValidations(value);
            }}
            options={mappings.map((item) => ({
              value: item.mapping_id,
              label: `${item.provider_key} · ${item.mapping_version} · ${item.enabled ? "已发布" : "待验证/已停用"}`,
            }))}
          />
          <Input placeholder="来源文件名" value={sourceFilename} onChange={(event) => setSourceFilename(event.target.value)} style={{ width: 240 }} />
          <Button type="primary" onClick={() => void stageImport()} loading={importLoading} disabled={!recordsText.trim() || !selectedMapping || !mappings.find((item) => item.mapping_id === selectedMapping)?.enabled}>暂存账单 JSON</Button>
        </Space>
        <Space wrap style={{ display: "flex", margin: "8px 0 12px" }}>
          <input
            type="file"
            multiple
            accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            onChange={(event) => {
              const files = Array.from(event.target.files ?? []);
              setBillingFiles(files);
              setBillingFile(files[0]);
              setFileBatchResults([]);
              setWorksheetOptions({});
              setWorksheetSelections({});
              for (const file of files.filter((item) => item.name.toLowerCase().endsWith(".xlsx"))) {
                const key = fileSelectionKey(file);
                setWorksheetLoading((current) => ({ ...current, [key]: true }));
                void assetReviewApi.inspectBillingWorkbookWorksheets(projectId, file)
                  .then((result) => {
                    const options = result.worksheets.map((sheet) => ({ label: `${sheet.name}${sheet.state === "hidden" ? "（隐藏）" : ""}`, value: sheet.name }));
                    setWorksheetOptions((current) => ({ ...current, [key]: options }));
                    if (!result.requires_selection && options[0]) {
                      setWorksheetSelections((current) => ({ ...current, [key]: options[0].value }));
                    }
                  })
                  .catch((error) => {
                    setWorksheetOptions((current) => ({ ...current, [key]: [] }));
                    message.error(`${file.name} 工作表识别失败：${error instanceof Error ? error.message : "无法读取工作簿"}`);
                  })
                  .finally(() => setWorksheetLoading((current) => ({ ...current, [key]: false })));
              }
            }}
          />
          {billingFiles.filter((file) => file.name.toLowerCase().endsWith(".xlsx")).map((file) => {
            const key = fileSelectionKey(file);
            const options = worksheetOptions[key] ?? [];
            return (
              <Space key={key} wrap>
                <Typography.Text>{file.name}</Typography.Text>
                <Select
                  style={{ minWidth: 240 }}
                  placeholder={options.length > 1 ? "请选择工作表" : "识别工作表中"}
                  loading={Boolean(worksheetLoading[key])}
                  disabled={Boolean(worksheetLoading[key]) || options.length === 0}
                  options={options}
                  value={worksheetSelections[key]}
                  onChange={(value) => setWorksheetSelections((current) => ({ ...current, [key]: value }))}
                />
              </Space>
            );
          })}
          <Button onClick={() => void previewFileMapping()} loading={previewLoading} disabled={!selectedMapping || !billingFile || !mappings.find((item) => item.mapping_id === selectedMapping)?.enabled}>预览字段映射</Button>
          <Button onClick={() => void validateMappingFile()} loading={mappingValidationLoading} disabled={!selectedMapping || !billingFile || mappings.find((item) => item.mapping_id === selectedMapping)?.enabled}>全文件验证版本</Button>
          <Button
            type="primary"
            onClick={() => void publishMapping()}
            loading={mappingPublishLoading}
            disabled={!selectedMapping || mappings.find((item) => item.mapping_id === selectedMapping)?.enabled
              || !mappingValidations.length || mappingValidations[0].validation_status !== "passed"}
          >验证通过后发布 / 重新启用</Button>
          <Button
            danger
            onClick={() => void disableMapping()}
            loading={mappingDisableLoading}
            disabled={!selectedMapping || !mappings.find((item) => item.mapping_id === selectedMapping)?.enabled}
          >停用当前版本</Button>
          <Button
            onClick={() => void stageFileImport()}
            loading={importLoading}
            disabled={!selectedMapping || billingFiles.length === 0 || importLoading
              || Object.values(worksheetLoading).some(Boolean)
              || billingFiles.some((file) => {
                const options = worksheetOptions[fileSelectionKey(file)] ?? [];
                return options.length > 1 && !worksheetSelections[fileSelectionKey(file)];
              })
              || !mappings.find((item) => item.mapping_id === selectedMapping)?.enabled}
          >
            批量上传 CSV/XLSX 并暂存
          </Button>
        </Space>
        {selectedMapping && mappingValidations.length > 0 && (
          <Card size="small" title="映射版本验证记录" style={{ marginBottom: 12 }}>
            <Table
              rowKey="validation_id"
              size="small"
              dataSource={mappingValidations}
              loading={mappingValidationLoading}
              pagination={{ pageSize: 5 }}
              expandable={{
                expandedRowRender: (row) => (
                  <Space direction="vertical" style={{ width: "100%" }}>
                    {row.result.missing_mapping_fields.map((field) => (
                      <Typography.Text type="danger" key={field}>未配置标准字段映射：{field}</Typography.Text>
                    ))}
                    {row.result.issues.map((issue) => (
                      <Typography.Text type="danger" key={issue.record_index}>
                        第 {issue.record_index + 1} 条：{issue.errors.join("；")}
                      </Typography.Text>
                    ))}
                    {row.result.issues_truncated && (
                      <Typography.Text type="secondary">仅展示前 {row.result.issue_limit} 条问题记录，完整无效数量见统计。</Typography.Text>
                    )}
                  </Space>
                ),
              }}
              columns={[
                { title: "验证文件", dataIndex: "source_filename", key: "source_filename" },
                { title: "状态", dataIndex: "validation_status", key: "validation_status", render: (value: string) => <Tag color={value === "passed" ? "success" : "error"}>{value === "passed" ? "通过" : "未通过"}</Tag> },
                { title: "记录数", dataIndex: "record_count", key: "record_count" },
                { title: "有效 / 无效", key: "counts", render: (_, row) => row.valid_count + " / " + row.invalid_count },
                { title: "验证时间", dataIndex: "created_at", key: "created_at", render: (value: number) => new Date(value * 1000).toLocaleString() },
                { title: "问题", key: "issues", render: (_, row) => row.result.issues.length ? <Typography.Text type="danger">{row.result.issues.length}{row.result.issues_truncated ? "+" : ""} 条问题</Typography.Text> : <Tag color="success">无错误</Tag> },
              ]}
            />
            {mappingValidations[0].validation_status === "failed" && (
              <Alert type="warning" showIcon message="最新一次全文件验证未通过，必须修正映射或账单数据并重新验证后才能发布。" />
            )}
          </Card>
        )}
        {mappingPreview && (
          <Card size="small" title={`映射预览：${mappingPreview.provider_key} · ${mappingPreview.mapping_version}`} style={{ marginBottom: 12 }}>
            <Space wrap>
              <Tag color="blue">总记录 {mappingPreview.total_record_count}</Tag>
              <Tag>样本 {mappingPreview.sample_count}</Tag>
              <Tag color={mappingPreview.missing_mapping_fields.length ? "error" : "success"}>
                未配置必需字段 {mappingPreview.missing_mapping_fields.length}
              </Tag>
            </Space>
            {mappingPreview.missing_mapping_fields.length > 0 && (
              <Alert type="error" showIcon style={{ marginTop: 8 }}
                message={`字段映射缺少：${mappingPreview.missing_mapping_fields.join("、")}`} />
            )}
            <Table size="small" rowKey="record_index" pagination={false}
              dataSource={mappingPreview.samples}
              columns={[
                { title: "行号", dataIndex: "record_index", key: "record_index" },
                { title: "标准化字段预览", key: "normalized", render: (_, row) => <Typography.Text code>{JSON.stringify(row.normalized)}</Typography.Text> },
                { title: "缺失值", key: "missing", render: (_, row) => row.missing_values.length ? <Tag color="warning">{row.missing_values.join("、")}</Tag> : <Tag color="success">样本必需值齐全</Tag> },
              ]}
              scroll={{ x: 700 }}
            />
            <Typography.Text type="secondary">此预览不会写入数据库。请核对字段含义与样本值后，再执行文件暂存。</Typography.Text>
          </Card>
        )}
        <Typography.Text type="secondary">
          文件按原始列名解析，必须使用已配置的字段映射版本；多工作表 Excel 需明确指定工作表。仅支持 UTF-8 CSV 和 XLSX。
        </Typography.Text>
        {fileBatchResults.length > 0 && (
          <Card size="small" title="本次批量导入结果" style={{ marginTop: 12 }}>
            <Table
              rowKey={(row) => `${row.filename}:${row.import_id ?? row.error ?? "failed"}`}
              size="small"
              pagination={false}
              dataSource={fileBatchResults}
              columns={[
                { title: "文件", dataIndex: "filename", key: "filename", ellipsis: true },
                { title: "结果", dataIndex: "status", key: "status", render: (value: string) => <Tag color={value === "succeeded" ? "success" : "error"}>{value === "succeeded" ? "已暂存" : "失败"}</Tag> },
                { title: "解析记录数", dataIndex: "parsed_record_count", key: "parsed_record_count", render: (value?: number) => value ?? "—" },
                { title: "导入批次", dataIndex: "import_id", key: "import_id", render: (value?: string) => value ?? "—" },
                { title: "错误信息", dataIndex: "error", key: "error", render: (value?: string) => value ? <Typography.Text type="danger">{value}</Typography.Text> : "—" },
              ]}
            />
            <Typography.Text type="secondary">每个文件独立调用导入接口并独立提交；单个文件失败不会回滚其他已成功文件。重复文件由服务端项目级摘要和映射版本幂等规则处理。</Typography.Text>
          </Card>
        )}
        <TextArea
          value={recordsText}
          onChange={(event) => setRecordsText(event.target.value)}
          rows={5}
          placeholder={'粘贴供应商账单 JSON 数组，例如：[{"record":{"id":"row-1"},"model":"model-ref","usage":{"operation":"generation"},"timestamp":1800000000,"billing":{"currency":"USD","amount":"0.12"}}]'}
        />
        <Card size="small" title="导入批次" style={{ marginTop: 16 }}>
          <Table
            rowKey="import_id"
            size="small"
            columns={importColumns}
            dataSource={imports}
            loading={mappingLoading}
            pagination={false}
            scroll={{ x: 850 }}
            locale={{ emptyText: <Empty description="暂无账单导入批次" /> }}
          />
        </Card>
        <Card
          size="small"
          title="批量导入任务历史"
          style={{ marginTop: 12 }}
          extra={<Button size="small" loading={importLoading} onClick={() => void recoverStaleBatchItems()}>恢复超时任务（15分钟）</Button>}
        >
          <Table
            rowKey="batch_id"
            size="small"
            dataSource={billingBatches}
            loading={mappingLoading}
            pagination={{ pageSize: 5 }}
            expandable={{
              expandedRowRender: (batch) => (
                <Table
                  rowKey="batch_item_id"
                  size="small"
                  pagination={false}
                  dataSource={batch.items}
                  columns={[
                    { title: "文件", dataIndex: "source_filename", key: "source_filename" },
                    { title: "工作表", dataIndex: "source_sheet_name", key: "source_sheet_name", render: (value: string) => value || "—" },
                    { title: "状态", dataIndex: "status", key: "status", render: (value: string) => <Tag color={value === "succeeded" ? "success" : value === "failed" ? "error" : "processing"}>{value}</Tag> },
                    { title: "记录数", dataIndex: "parsed_record_count", key: "parsed_record_count", render: (value?: number | null) => value ?? "—" },
                    { title: "尝试次数", dataIndex: "attempt_count", key: "attempt_count" },
                    { title: "错误", dataIndex: "error_message", key: "error_message", render: (value: string) => value || "—" },
                    { title: "导入批次 ID", dataIndex: "import_id", key: "import_id", render: (value?: string | null) => value || "—" },
                    {
                      title: "操作",
                      key: "action",
                      render: (_, item) => item.status === "failed" || item.status === "pending"
                        ? <Button size="small" loading={importLoading} onClick={() => void retryBatchItem(batch, item)}>重新上传</Button>
                        : "—",
                    },
                  ]}
                />
              ),
            }}
            columns={[
              { title: "批次 ID", dataIndex: "batch_id", key: "batch_id" },
              { title: "文件数", key: "files", render: (_, row) => `${row.succeeded_files} / ${row.total_files} 成功，${row.failed_files} 失败` },
              { title: "状态", dataIndex: "status", key: "status", render: (value: string) => <Tag color={value === "completed" ? "success" : value === "partial" || value === "failed" ? "warning" : "processing"}>{value}</Tag> },
              { title: "创建时间", dataIndex: "created_at", key: "created_at", render: (value: number) => new Date(value * 1000).toLocaleString() },
            ]}
            locale={{ emptyText: <Empty description="暂无批量导入任务" /> }}
          />
        </Card>
      </Card>
      <Modal
        title={`账单导入明细（${lineTotal}）`}
        open={linesOpen}
        onCancel={() => setLinesOpen(false)}
        footer={<Button onClick={() => setLinesOpen(false)}>关闭</Button>}
        width={1000}
      >
        <Space style={{ marginBottom: 12 }}>
          <Select
            allowClear
            placeholder="按匹配状态筛选"
            style={{ width: 200 }}
            value={lineMatchStatus}
            onChange={(value) => {
              setLineMatchStatus(value);
              if (activeImportId) void loadLines(activeImportId, 1, value);
            }}
            options={[
              { value: "pending", label: "待匹配" },
              { value: "matched", label: "已匹配" },
              { value: "ambiguous", label: "多候选" },
              { value: "unmatched", label: "未匹配" },
              { value: "mismatch", label: "存在差异" },
              { value: "ignored", label: "已忽略" },
            ]}
          />
          <Button onClick={() => {
            setLineMatchStatus(undefined);
            if (activeImportId) void loadLines(activeImportId, 1, undefined);
          }}>清除筛选</Button>
        </Space>
        <Table
          rowKey="line_id"
          size="small"
          columns={lineColumns}
          dataSource={lines}
          loading={linesLoading}
          pagination={{
            current: linePage,
            pageSize: linePageSize,
            total: lineTotal,
            showSizeChanger: false,
            onChange: (page) => {
              if (activeImportId) void loadLines(activeImportId, page);
            },
          }}
          scroll={{ x: 900 }}
          expandable={{
            expandedRowRender: (row) => (
              <Space direction="vertical" style={{ width: "100%" }}>
                {row.validation_errors.map((error) => <Typography.Text type="danger" key={error}>{error}</Typography.Text>)}
                {row.candidate_invocations.length > 0 && (
                  <>
                    <Typography.Text strong>候选平台模型调用（{row.candidate_invocations.length}）</Typography.Text>
                    {row.candidate_invocations.map((candidate) => (
                      <Card key={candidate.invocation_id} size="small">
                        <Space direction="vertical" style={{ width: "100%" }} size={4}>
                          <Typography.Text copyable>{candidate.invocation_id}</Typography.Text>
                          <Typography.Text>
                            模型：{candidate.model_ref}；操作：{candidate.operation}
                          </Typography.Text>
                          <Typography.Text>
                            调用时间：{new Date(candidate.created_at * 1000).toLocaleString()}；
                            状态：{candidate.status}
                          </Typography.Text>
                          <Typography.Text>
                            Input：{candidate.input_tokens ?? "不可用"}；
                            Output：{candidate.output_tokens ?? "不可用"}；
                            Total：{candidate.total_tokens ?? "不可用"}
                          </Typography.Text>
                          <Typography.Text>
                            成本：{candidate.pricing_status === "estimated" && candidate.total_cost != null
                              ? `${candidate.pricing_currency ?? ""} ${candidate.total_cost}`
                              : "不可比较"}
                          </Typography.Text>
                          <Button size="small" onClick={() => {
                            setReviewLine(row);
                            setReviewDecision("confirm");
                            setReviewRationale("");
                            setReviewInvocationId(candidate.invocation_id);
                          }}>选择此调用进行人工复核</Button>
                        </Space>
                      </Card>
                    ))}
                  </>
                )}
                <Typography.Text type="secondary">对账差异与匹配依据</Typography.Text>
                <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{JSON.stringify(row.discrepancy, null, 2)}</pre>
                <Typography.Text type="secondary">原始记录</Typography.Text>
                <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{JSON.stringify(row.raw_record, null, 2)}</pre>
              </Space>
            ),
          }}
          locale={{ emptyText: <Empty description="当前批次没有账单明细" /> }}
        />
      </Modal>
      <Modal
        title="账单复核任务详情与证据"
        open={reviewTaskDetailOpen}
        onCancel={() => setReviewTaskDetailOpen(false)}
        footer={<Button onClick={() => setReviewTaskDetailOpen(false)}>关闭</Button>}
        width={960}
      >
        {reviewTaskDetail && (
          <Space direction="vertical" style={{ width: "100%" }} size="middle">
            <Typography.Title level={5}>任务信息</Typography.Title>
            <Typography.Paragraph>
              任务 ID：{reviewTaskDetail.task_id}；状态：{reviewTaskDetail.status}；负责人：{reviewTaskDetail.assignee_username || reviewTaskDetail.assigned_to || "未分配"}；截止时间：{reviewTaskDetail.due_at ? new Date(reviewTaskDetail.due_at * 1000).toLocaleString() : "未配置"}
            </Typography.Paragraph>
            <Card size="small" title="申请延期与审计历史">
              <Space direction="vertical" style={{ width: "100%" }}>
                <Typography.Text type="secondary">仅任务负责人或项目负责人可申请。新截止时间必须晚于当前截止时间，审批结果会追加审计事件。</Typography.Text>
                <Input
                  type="datetime-local"
                  value={extensionDueAt}
                  onChange={(event) => setExtensionDueAt(event.target.value)}
                  style={{ maxWidth: 320 }}
                />
                <TextArea
                  value={extensionRationale}
                  onChange={(event) => setExtensionRationale(event.target.value)}
                  rows={2}
                  maxLength={2000}
                  showCount
                  placeholder="填写延期原因及需要补充的工作"
                />
                <Space wrap>
                  <Button type="primary" loading={extensionSubmitting} onClick={() => void submitBillingTaskExtensionRequest()} disabled={!reviewTaskDetail.due_at}>提交延期申请</Button>
                  <Button loading={extensionEventsLoading} onClick={() => void openBillingTaskExtensionEvents(reviewTaskDetail.task_id)}>查看延期审计历史</Button>
                </Space>
                {!reviewTaskDetail.due_at && <Typography.Text type="secondary">该任务未配置 SLA 截止时间，不能申请延期。</Typography.Text>}
              </Space>
            </Card>
            <Typography.Paragraph>
              来源：{reviewTaskDetail.source_filename}；记录：{reviewTaskDetail.billing_line.external_record_key}；账单状态：{reviewTaskDetail.billing_line.match_status}
            </Typography.Paragraph>
            <Typography.Title level={5}>标准化账单数据</Typography.Title>
            <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", maxHeight: 240, overflow: "auto" }}>
              {JSON.stringify(reviewTaskDetail.billing_line.normalized_record, null, 2)}
            </pre>
            <Typography.Title level={5}>原始账单记录</Typography.Title>
            <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", maxHeight: 240, overflow: "auto" }}>
              {JSON.stringify(reviewTaskDetail.billing_line.raw_record, null, 2)}
            </pre>
            <Typography.Title level={5}>校验错误与差异依据</Typography.Title>
            <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", maxHeight: 200, overflow: "auto" }}>
              {JSON.stringify({
                validation_errors: reviewTaskDetail.billing_line.validation_errors,
                discrepancy: reviewTaskDetail.billing_line.discrepancy,
              }, null, 2)}
            </pre>
            <Typography.Title level={5}>候选模型调用</Typography.Title>
            <Table<AssetReviewBillingReviewTaskDetail["billing_line"]["candidate_invocations"][number]>
              rowKey="invocation_id"
              size="small"
              pagination={false}
              dataSource={reviewTaskDetail.billing_line.candidate_invocations}
              columns={[
                { title: "调用 ID", dataIndex: "invocation_id", key: "invocation_id", ellipsis: true },
                { title: "模型", dataIndex: "model_ref", key: "model_ref" },
                { title: "操作", dataIndex: "operation", key: "operation" },
                { title: "状态", dataIndex: "status", key: "status" },
                { title: "Token", key: "tokens", render: (_, item) => item.total_tokens ?? ((item.input_tokens ?? 0) + (item.output_tokens ?? 0)) },
                { title: "成本", key: "cost", render: (_, item) => item.total_cost == null ? "未估算" : `${item.pricing_currency || ""} ${item.total_cost}` },
                { title: "操作", key: "copy", render: (_, item) => <Button size="small" onClick={() => { if (!navigator.clipboard?.writeText) { message.warning("当前浏览器不支持剪贴板访问"); return; } void navigator.clipboard.writeText(item.invocation_id).then(() => message.success("已复制调用 ID")).catch(() => message.error("复制失败，请手动选择调用 ID")); }}>复制 ID</Button> },
              ]}
              locale={{ emptyText: <Empty description="没有可展示的候选调用" /> }}
              scroll={{ x: 800 }}
            />
            <Typography.Title level={5}>复核意见与答复记录</Typography.Title>
            <Space direction="vertical" style={{ width: "100%" }}>
              <Select
                value={reviewTaskNoteType}
                onChange={(value) => {
                  setReviewTaskNoteType(value);
                  if (value !== "reply") setReviewTaskNoteParentId(undefined);
                }}
                options={[
                  { label: "复核意见", value: "review" },
                  { label: "答复意见", value: "reply" },
                  { label: "最终决定", value: "decision" },
                ]}
                style={{ width: 180 }}
              />
              {reviewTaskNoteType === "reply" && (
                <Select
                  value={reviewTaskNoteParentId}
                  onChange={setReviewTaskNoteParentId}
                  placeholder="选择要回复的意见"
                  options={reviewTaskNotes.map((note) => ({
                    label: (note.note_type === "review" ? "复核意见" : note.note_type === "decision" ? "最终决定" : "答复") + " · " + note.content.slice(0, 60),
                    value: note.note_id,
                  }))}
                  style={{ width: "100%" }}
                />
              )}
              <TextArea
                value={reviewTaskNoteContent}
                onChange={(event) => setReviewTaskNoteContent(event.target.value)}
                placeholder="填写复核意见、补充答复或最终决定；提交后不可覆盖或删除"
                maxLength={10000}
                rows={4}
                showCount
              />
              <Select
                mode="multiple"
                value={reviewTaskNoteEvidenceIds}
                onChange={setReviewTaskNoteEvidenceIds}
                placeholder="关联本任务的证据附件（可选）"
                options={reviewTaskEvidence.map((item) => ({ label: item.filename, value: item.evidence_id }))}
                maxTagCount="responsive"
                style={{ width: "100%" }}
              />
              <Button type="primary" loading={reviewTaskNoteSubmitting} onClick={() => void submitReviewTaskNote()}>
                追加复核意见
              </Button>
            </Space>
            <Table<AssetReviewBillingReviewTaskNote>
              rowKey="note_id" size="small" pagination={false} loading={reviewTaskNotesLoading} dataSource={reviewTaskNotes}
              columns={[
                { title: "类型", dataIndex: "note_type", key: "note_type", render: (value: string) => value === "review" ? "复核意见" : value === "reply" ? "答复" : "最终决定" },
                { title: "内容", dataIndex: "content", key: "content", render: (value: string) => <Typography.Paragraph style={{ whiteSpace: "pre-wrap", marginBottom: 0 }}>{value}</Typography.Paragraph> },
                { title: "操作人", dataIndex: "created_by", key: "created_by" },
                { title: "时间", dataIndex: "created_at", key: "created_at", render: (value: number) => new Date(value * 1000).toLocaleString() },
                { title: "关联证据", dataIndex: "evidence", key: "evidence", render: (items: AssetReviewBillingReviewTaskNote["evidence"]) => items.length ? items.map((item) => item.filename).join("、") : "—" },
              ]}
              locale={{ emptyText: <Empty description="尚无复核意见记录" /> }} scroll={{ x: 900 }}
            />
            <Typography.Title level={5}>复核证据附件</Typography.Title>
            <Space wrap>
              <Input placeholder="证据说明（可选）" value={reviewTaskEvidenceDescription} onChange={(event) => setReviewTaskEvidenceDescription(event.target.value)} maxLength={2000} style={{ width: 280 }} />
              <label>
                <input type="file" disabled={reviewTaskEvidenceUploading} onChange={(event) => {
                  const file = event.currentTarget.files?.[0];
                  if (file) void uploadReviewTaskEvidence(file, reviewTaskDetail.task_id);
                  event.currentTarget.value = "";
                }} />
              </label>
              {reviewTaskEvidenceUploading && <Typography.Text type="secondary">正在上传…</Typography.Text>}
            </Space>
            <Table<AssetReviewBillingReviewTaskEvidence>
              rowKey="evidence_id" size="small" pagination={false} loading={reviewTaskEvidenceLoading} dataSource={reviewTaskEvidence}
              columns={[
                { title: "文件", dataIndex: "filename", key: "filename", ellipsis: true },
                { title: "大小", dataIndex: "byte_size", key: "byte_size", render: (value: number) => (value / 1024).toFixed(1) + " KB" },
                { title: "SHA-256", dataIndex: "sha256", key: "sha256", ellipsis: true },
                { title: "上传人", dataIndex: "uploaded_by", key: "uploaded_by" },
                { title: "上传时间", dataIndex: "created_at", key: "created_at", render: (value: number) => new Date(value * 1000).toLocaleString() },
                { title: "说明", dataIndex: "description", key: "description", ellipsis: true },
                { title: "操作", key: "download", render: (_, item) => <Button size="small" onClick={() => void downloadReviewTaskEvidence(item)}>下载</Button> },
              ]}
              locale={{ emptyText: <Empty description="尚无复核证据附件" /> }} scroll={{ x: 900 }}
            />
          </Space>
        )}
      </Modal>
      <Modal
        title="延期审批"
        open={Boolean(extensionDecisionTarget)}
        confirmLoading={extensionDecisionSubmitting}
        okText={extensionDecision === "approved" ? "确认批准" : "确认驳回"}
        cancelText="取消"
        onCancel={() => setExtensionDecisionTarget(undefined)}
        onOk={() => void decideBillingTaskExtensionRequest()}
      >
        {extensionDecisionTarget && (
          <Space direction="vertical" style={{ width: "100%" }}>
            <Typography.Text>任务：{extensionDecisionTarget.task_id}</Typography.Text>
            <Typography.Text>原截止时间：{extensionDecisionTarget.current_due_at ? new Date(extensionDecisionTarget.current_due_at * 1000).toLocaleString() : "—"}</Typography.Text>
            <Typography.Text>申请截止时间：{new Date(extensionDecisionTarget.requested_due_at * 1000).toLocaleString()}</Typography.Text>
            <Typography.Paragraph>申请理由：{extensionDecisionTarget.rationale}</Typography.Paragraph>
            <TextArea
              value={extensionDecisionComment}
              onChange={(event) => setExtensionDecisionComment(event.target.value)}
              rows={3}
              maxLength={2000}
              showCount
              placeholder="填写审批意见；批准或驳回均需留存理由"
            />
          </Space>
        )}
      </Modal>
      <Modal
        title="延期审计历史"
        open={extensionEventsOpen}
        onCancel={() => setExtensionEventsOpen(false)}
        footer={<Button onClick={() => setExtensionEventsOpen(false)}>关闭</Button>}
        width={900}
      >
        <Table
          rowKey={(row) => String(row.event_id)}
          size="small"
          loading={extensionEventsLoading}
          dataSource={extensionEvents}
          pagination={{ pageSize: 10 }}
          columns={[
            { title: "事件", dataIndex: "event_type", key: "event_type" },
            { title: "原截止时间", dataIndex: "from_due_at", key: "from_due_at", render: (value?: number | null) => value ? new Date(value * 1000).toLocaleString() : "—" },
            { title: "新截止时间", dataIndex: "to_due_at", key: "to_due_at", render: (value?: number | null) => value ? new Date(value * 1000).toLocaleString() : "—" },
            { title: "操作人", dataIndex: "actor_user_id", key: "actor_user_id" },
            { title: "意见", dataIndex: "comment", key: "comment", ellipsis: true },
            { title: "时间", dataIndex: "created_at", key: "created_at", render: (value: number) => value ? new Date(value * 1000).toLocaleString() : "—" },
          ]}
          locale={{ emptyText: <Empty description="暂无延期事件" /> }}
        />
      </Modal>
      <Modal
        title="复核任务操作历史"
        open={reviewTaskHistoryOpen}
        onCancel={() => setReviewTaskHistoryOpen(false)}
        footer={<Button onClick={() => setReviewTaskHistoryOpen(false)}>关闭</Button>}
      >
        <Table<AssetReviewBillingReviewTaskEvent>
          rowKey="event_id"
          size="small"
          loading={reviewTaskHistoryLoading}
          dataSource={reviewTaskHistory}
          pagination={false}
          columns={[
            { title: "操作", dataIndex: "event_type", key: "event_type" },
            { title: "原状态", dataIndex: "from_status", key: "from_status" },
            { title: "新状态", dataIndex: "to_status", key: "to_status" },
            { title: "操作人", dataIndex: "actor_user_id", key: "actor_user_id" },
            { title: "时间", dataIndex: "created_at", key: "created_at", render: (value: number) => new Date(value * 1000).toLocaleString() },
            { title: "说明", dataIndex: "comment", key: "comment" },
          ]}
        />
      </Modal>
      <Modal
        title={`平台侧未关联调用（${unbilledTotal}）`}
        open={unbilledOpen}
        onCancel={() => setUnbilledOpen(false)}
        footer={<Button onClick={() => setUnbilledOpen(false)}>关闭</Button>}
        width={1100}
      >
        <Alert
          type="info"
          showIcon
          message="此列表仅表示当前项目中尚未关联任何账单明细的平台模型调用，不据此断言供应商漏单；需结合账单覆盖范围和导入批次判断。"
          style={{ marginBottom: 12 }}
        />
        <Table
          rowKey="invocation_id"
          size="small"
          loading={unbilledLoading}
          dataSource={unbilledItems}
          pagination={{
            current: unbilledPage, pageSize: unbilledPageSize, total: unbilledTotal,
            showSizeChanger: false,
            onChange: (page) => void loadUnbilledInvocations(page),
          }}
          scroll={{ x: 1000 }}
          columns={[
            { title: "调用 ID", dataIndex: "invocation_id", key: "invocation_id", ellipsis: true },
            { title: "模型", dataIndex: "model_ref", key: "model_ref", ellipsis: true },
            { title: "操作", dataIndex: "operation", key: "operation" },
            { title: "调用时间", dataIndex: "created_at", key: "created_at", render: (value: number) => new Date(value * 1000).toLocaleString() },
            { title: "状态", dataIndex: "status", key: "status" },
            { title: "Input / Output Token", key: "tokens", render: (_, row) => `${row.input_tokens ?? "—"} / ${row.output_tokens ?? "—"}` },
            { title: "成本", key: "cost", render: (_, row) => row.pricing_status === "estimated" && row.total_cost != null ? `${row.pricing_currency ?? ""} ${row.total_cost}` : "不可比较" },
            { title: "请求 ID", dataIndex: "provider_request_id", key: "provider_request_id", ellipsis: true },
          ]}
          locale={{ emptyText: <Empty description="没有未关联的平台模型调用" /> }}
        />
      </Modal>
      <Modal
        title="字段映射生命周期历史"
        open={mappingHistoryOpen}
        onCancel={() => setMappingHistoryOpen(false)}
        footer={<Button onClick={() => setMappingHistoryOpen(false)}>关闭</Button>}
        width={800}
      >
        <Table
          rowKey="event_id"
          size="small"
          dataSource={mappingEvents}
          loading={mappingHistoryLoading}
          pagination={{ pageSize: 10 }}
          columns={[
            { title: "事件", dataIndex: "event_type", key: "event_type", render: (value: string) => (({ created: "创建", enabled: "启用", disabled: "停用" } as Record<string, string>)[value] ?? value) },
            { title: "原状态", dataIndex: "from_enabled", key: "from_enabled", render: (value?: boolean | null) => value == null ? "—" : value ? "启用" : "停用" },
            { title: "新状态", dataIndex: "to_enabled", key: "to_enabled", render: (value: boolean) => value ? "启用" : "停用" },
            { title: "操作人", dataIndex: "actor_user_id", key: "actor_user_id" },
            { title: "时间", dataIndex: "created_at", key: "created_at", render: (value: number) => new Date(value * 1000).toLocaleString() },
          ]}
          locale={{ emptyText: <Empty description="暂无字段映射生命周期事件" /> }}
        />
      </Modal>
      <Modal
        title="账单对账审计历史"
        open={historyOpen}
        onCancel={() => setHistoryOpen(false)}
        footer={<Button onClick={() => setHistoryOpen(false)}>关闭</Button>}
        width={900}
      >
        <Table
          rowKey={(row) => String(row.event_id)}
          size="small"
          loading={historyLoading}
          dataSource={historyEvents}
          pagination={{ pageSize: 10 }}
          columns={[
            { title: "事件", dataIndex: "event_type", key: "event_type" },
            { title: "原状态", dataIndex: "from_status", key: "from_status" },
            { title: "新状态", dataIndex: "to_status", key: "to_status" },
            { title: "操作人", dataIndex: "actor_user_id", key: "actor_user_id" },
            { title: "时间", dataIndex: "created_at", key: "created_at", render: (value: number) => new Date(value * 1000).toLocaleString() },
            { title: "详情", dataIndex: "details", key: "details", render: (value: unknown) => <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", maxWidth: 360 }}>{JSON.stringify(value, null, 2)}</pre> },
          ]}
          locale={{ emptyText: <Empty description="暂无对账审计事件" /> }}
        />
      </Modal>
      <Modal
        title="账单匹配人工复核"
        open={Boolean(reviewLine)}
        confirmLoading={reviewSubmitting}
        okText="提交复核"
        cancelText="取消"
        onCancel={() => setReviewLine(undefined)}
        onOk={async () => {
          if (!reviewLine || !activeImportId) return;
          if (!reviewRationale.trim()) {
            message.warning("请填写人工复核理由");
            return;
          }
          if (reviewDecision === "confirm" && !reviewInvocationId.trim()) {
            message.warning("确认匹配必须填写模型调用 ID");
            return;
          }
          setReviewSubmitting(true);
          try {
            await assetReviewApi.reviewBillingImportLine(projectId, activeImportId, reviewLine.line_id, {
              decision: reviewDecision,
              rationale: reviewRationale.trim(),
              ...(reviewDecision === "confirm" ? { invocation_id: reviewInvocationId.trim() } : {}),
            });
            message.success(reviewDecision === "confirm" ? "已人工确认匹配" : "已驳回该账单匹配");
            setReviewLine(undefined);
            await Promise.all([loadLines(activeImportId, linePage), load(), loadReviewTasks(reviewTaskPage)]);
          } catch (error) {
            message.error(error instanceof Error ? error.message : "人工复核失败");
          } finally {
            setReviewSubmitting(false);
          }
        }}
      >
        {reviewLine && (
          <Space direction="vertical" style={{ width: "100%" }}>
            <Typography.Text>账单记录：{reviewLine.external_record_key}</Typography.Text>
            <Typography.Text>当前状态：{reviewLine.match_status}</Typography.Text>
            <Select
              value={reviewDecision}
              onChange={setReviewDecision}
              style={{ width: "100%" }}
              options={[
                { value: "confirm", label: "确认匹配" },
                { value: "reject", label: "驳回并忽略" },
              ]}
            />
            {reviewDecision === "confirm" && (
              <Input
                value={reviewInvocationId}
                onChange={(event) => setReviewInvocationId(event.target.value)}
                placeholder="模型调用 invocation_id（可从候选依据中复制）"
              />
            )}
            <TextArea
              value={reviewRationale}
              onChange={(event) => setReviewRationale(event.target.value)}
              rows={4}
              maxLength={4000}
              showCount
              placeholder="填写人工复核依据；该内容将进入不可变审计事件"
            />
          </Space>
        )}
      </Modal>
    </>
  );
}
