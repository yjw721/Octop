import { useCallback, useEffect, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Input,
  InputNumber,
  Modal,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { Check, RefreshCw, ScanSearch, X } from "lucide-react";
import {
  assetReviewApi,
  type AssetReviewDocument,
  type AssetReviewFactProposal,
} from "../../api/modules/assetReview";

type Props = {
  projectId: string;
  documents: AssetReviewDocument[];
  memberRole?: string;
};

export default function FactProposalsPanel({
  projectId,
  documents,
  memberRole,
}: Props) {
  const [items, setItems] = useState<AssetReviewFactProposal[]>([]);
  const [loading, setLoading] = useState(false);
  const [working, setWorking] = useState<string>();
  const [subjectKey, setSubjectKey] = useState("");
  const [periodKey, setPeriodKey] = useState("");
  const [currency, setCurrency] = useState("");
  const [consolidationScope, setConsolidationScope] = useState("");
  const [sourcePriority, setSourcePriority] = useState(0);
  const [editing, setEditing] = useState<AssetReviewFactProposal>();
  const [revisionValue, setRevisionValue] = useState("");
  const [revisionUnit, setRevisionUnit] = useState("");
  const [revisionSubject, setRevisionSubject] = useState("");
  const [revisionPeriod, setRevisionPeriod] = useState("");
  const [revisionCurrency, setRevisionCurrency] = useState("");
  const [revisionConsolidation, setRevisionConsolidation] = useState("");
  const [revisionPriority, setRevisionPriority] = useState(0);
  const [revisionRationale, setRevisionRationale] = useState("");
  const [unmatchedRequiredMappings, setUnmatchedRequiredMappings] = useState<
    Array<{
      mapping_code?: string;
      field_code: string;
      source_sheet_or_section?: string;
      source_location?: string;
      applicable_conditions?: string;
    }>
  >([]);
  const [scopeSuggestions, setScopeSuggestions] = useState<{
    subject_name_candidates: Array<{
      value: string;
      matched_label?: string;
      source_text?: string;
      source_locator?: Record<string, unknown>;
    }>;
    client_name_candidates: Array<{
      value: string;
      matched_label?: string;
      source_text?: string;
      source_locator?: Record<string, unknown>;
    }>;
    period_candidates: Array<{
      value: string;
      source_text?: string;
      source_locator?: Record<string, unknown>;
    }>;
    valuation_date_candidates: Array<{
      value: string;
      source_text?: string;
      source_locator?: Record<string, unknown>;
    }>;
    currency_candidates: Array<{
      value: string;
      source_text?: string;
      source_locator?: Record<string, unknown>;
    }>;
    consolidation_scope_candidates: Array<{
      value: string;
      source_text?: string;
      source_locator?: Record<string, unknown>;
    }>;
    requires_professional_confirmation: boolean;
  }>();

  const canGenerate = ["project_owner", "preparer", "admin"].includes(memberRole ?? "");
  const canReview = [
    "project_owner",
    "professional_reviewer",
    "admin",
  ].includes(memberRole ?? "");

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const result = await assetReviewApi.listFactProposals(projectId);
      setItems(result.items);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "字段抽取提案加载失败");
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  const generate = async (document: AssetReviewDocument) => {
    setWorking(document.document_id);
    try {
      const result = await assetReviewApi.generateFactProposals(
        projectId,
        document.document_id,
        {
          subject_key: subjectKey.trim(),
          period_key: periodKey.trim(),
          currency: currency.trim().toUpperCase(),
          consolidation_scope: consolidationScope.trim(),
          source_priority: sourcePriority,
        },
      );
      setScopeSuggestions(result.scope_suggestions);
      setUnmatchedRequiredMappings(result.unmatched_required_mappings);
      await load();
      message.success(`字段提案生成完成：新增/复用 ${result.proposal_count} 条候选`);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "字段提案生成失败");
    } finally {
      setWorking(undefined);
    }
  };

  const review = async (
    proposal: AssetReviewFactProposal,
    decision: "confirmed" | "rejected",
  ) => {
    setWorking(proposal.proposal_id);
    try {
      await assetReviewApi.reviewFactProposal(
        proposal.proposal_id,
        decision,
        decision === "confirmed" ? "专业人员核对原始证据后确认" : "专业人员核对后拒绝",
      );
      await load();
      message.success(decision === "confirmed" ? "提案已确认并生成已确认事实" : "提案已拒绝");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "提案审核失败");
    } finally {
      setWorking(undefined);
    }
  };

  const openRevision = (proposal: AssetReviewFactProposal) => {
    setEditing(proposal);
    setRevisionValue(
      typeof proposal.candidate_value === "string"
        ? proposal.candidate_value
        : JSON.stringify(proposal.candidate_value),
    );
    setRevisionUnit(proposal.unit ?? "");
    setRevisionSubject(proposal.subject_key ?? "");
    setRevisionPeriod(proposal.period_key ?? "");
    setRevisionCurrency(proposal.currency ?? "");
    setRevisionConsolidation(proposal.consolidation_scope ?? "");
    setRevisionPriority(proposal.source_priority ?? 0);
    setRevisionRationale("");
  };

  const applyUniqueScopeSuggestions = () => {
    if (!scopeSuggestions) return;
    if (!periodKey.trim() && scopeSuggestions.period_candidates.length === 1) {
      setPeriodKey(scopeSuggestions.period_candidates[0].value);
    }
    if (!currency.trim() && scopeSuggestions.currency_candidates.length === 1) {
      setCurrency(scopeSuggestions.currency_candidates[0].value);
    }
    if (
      !consolidationScope.trim()
      && scopeSuggestions.consolidation_scope_candidates.length === 1
    ) {
      setConsolidationScope(
        scopeSuggestions.consolidation_scope_candidates[0].value,
      );
    }
    message.info("仅填入唯一识别建议；主体标识仍需人工选择确认。");
  };

  const saveRevision = async () => {
    if (!editing || !revisionRationale.trim()) {
      message.warning("请填写修订理由");
      return;
    }
    setWorking(editing.proposal_id);
    try {
      await assetReviewApi.reviseFactProposal(editing.proposal_id, {
        candidate_value: revisionValue,
        subject_key: revisionSubject.trim(),
        period_key: revisionPeriod.trim(),
        unit: revisionUnit.trim(),
        currency: revisionCurrency.trim().toUpperCase(),
        consolidation_scope: revisionConsolidation.trim(),
        source_priority: revisionPriority,
        rationale: revisionRationale.trim(),
      });
      setEditing(undefined);
      await load();
      message.success("提案修订已保存，保留原始版本及审计记录");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "提案修订失败");
    } finally {
      setWorking(undefined);
    }
  };

  const columns: ColumnsType<AssetReviewFactProposal> = [
    { title: "字段编码", dataIndex: "field_code", width: 170 },
    { title: "匹配别名", dataIndex: "matched_alias", width: 130 },
    { title: "对象", dataIndex: "subject_key", width: 120 },
    { title: "期间", dataIndex: "period_key", width: 100 },
    { title: "币种", dataIndex: "currency", width: 80 },
    { title: "合并口径", dataIndex: "consolidation_scope", width: 110 },
    { title: "来源优先级", dataIndex: "source_priority", width: 100 },
    {
      title: "映射规则",
      width: 150,
      render: (_, row) => {
        const mapping = row.scope_metadata?.institution_mapping as
          | Record<string, unknown>
          | undefined;
        return String(mapping?.mapping_code ?? "字段字典匹配");
      },
    },
    {
      title: "来源优先级规则",
      width: 260,
      render: (_, row) => {
        const mapping = row.scope_metadata?.institution_mapping as
          | Record<string, unknown>
          | undefined;
        return String(mapping?.source_priority_rule ?? "未配置");
      },
    },
    {
      title: "适用条件",
      width: 240,
      render: (_, row) => {
        const mapping = row.scope_metadata?.institution_mapping as
          | Record<string, unknown>
          | undefined;
        return String(mapping?.applicable_conditions ?? "未配置");
      },
    },
    {
      title: "表格上下文",
      width: 240,
      render: (_, row) => {
        const mapping = row.scope_metadata?.institution_mapping as
          | Record<string, unknown>
          | undefined;
        return String(mapping?.context_text ?? "—");
      },
    },
    {
      title: "源位置",
      width: 240,
      render: (_, row) => {
        const mapping = row.scope_metadata?.institution_mapping as
          | Record<string, unknown>
          | undefined;
        return String(mapping?.source_location ?? "未限定");
      },
    },
    {
      title: "机构源字段",
      width: 180,
      render: (_, row) => {
        const mapping = row.scope_metadata?.institution_mapping as
          | Record<string, unknown>
          | undefined;
        const sourceNames = mapping?.source_field_names;
        return Array.isArray(sourceNames) ? sourceNames.join("、") : "—";
      },
    },
    {
      title: "提取方式",
      width: 150,
      render: (_, row) => {
        const mapping = row.scope_metadata?.institution_mapping as
          | Record<string, unknown>
          | undefined;
        return String(mapping?.extraction_method ?? "文本标签匹配");
      },
    },
    {
      title: "转换提示",
      width: 220,
      render: (_, row) => {
        const normalization = row.scope_metadata?.normalization as
          | Record<string, unknown>
          | undefined;
        const warnings = normalization?.warnings;
        return Array.isArray(warnings) && warnings.length
          ? String(warnings.join("；"))
          : "无";
      },
    },
    {
      title: "修订版本",
      dataIndex: "revision_number",
      width: 90,
      render: (value: number | undefined) => `v${(value ?? 0) + 1}`,
    },
    {
      title: "候选值",
      dataIndex: "candidate_value",
      width: 180,
      render: (value: unknown) =>
        typeof value === "string" ? value : JSON.stringify(value),
    },
    {
      title: "置信度",
      dataIndex: "confidence",
      width: 90,
      render: (value: number) => `${Math.round(value * 100)}%`,
    },
    {
      title: "证据原文",
      dataIndex: "source_text",
      width: 260,
      render: (value: string) => (
        <Typography.Text ellipsis={{ tooltip: value }} style={{ maxWidth: 240 }}>
          {value}
        </Typography.Text>
      ),
    },
    {
      title: "来源定位",
      dataIndex: "source_locator",
      width: 150,
      render: (value: Record<string, unknown>) => (
        <Typography.Text code>{JSON.stringify(value)}</Typography.Text>
      ),
    },
    {
      title: "状态",
      dataIndex: "status",
      width: 90,
      render: (value: AssetReviewFactProposal["status"]) => (
        <Tag
          color={
            value === "confirmed"
              ? "success"
              : value === "rejected"
                ? "error"
                : "processing"
          }
        >
          {value === "confirmed" ? "已确认" : value === "rejected" ? "已拒绝" : "待审核"}
        </Tag>
      ),
    },
    {
      title: "操作",
      key: "actions",
      width: 240,
      render: (_, row) => row.status === "pending" && canReview ? (
        <Space>
          <Button
            size="small"
            onClick={() => openRevision(row)}
            disabled={working === row.proposal_id}
          >
            修订
          </Button>
          <Button
            size="small"
            type="primary"
            icon={<Check size={13} />}
            loading={working === row.proposal_id}
            onClick={() => void review(row, "confirmed")}
          >
            确认
          </Button>
          <Button
            size="small"
            danger
            icon={<X size={13} />}
            loading={working === row.proposal_id}
            onClick={() => void review(row, "rejected")}
          >
            拒绝
          </Button>
        </Space>
      ) : null,
    },
  ];

  return (
    <Card
      title="字段抽取与专业确认"
      size="small"
      style={{ marginTop: 20 }}
      extra={
        <Button
          size="small"
          icon={<RefreshCw size={13} />}
          onClick={() => void load()}
        >
          刷新
        </Button>
      }
    >
      <Alert
        type="info"
        showIcon
        message="系统只使用项目绑定标准包中已确认的字段字典生成候选。候选提案不会直接进入报告，须由专业审核人员核对原文及定位后确认。"
        style={{ marginBottom: 12 }}
      />
      {canGenerate ? (
        <>
          <Space wrap style={{ marginBottom: 10 }}>
            <Input
              allowClear
              value={subjectKey}
              onChange={(event) => setSubjectKey(event.target.value)}
              placeholder="对象标识（可选）"
              maxLength={256}
              style={{ width: 190 }}
            />
            <Input
              allowClear
              value={periodKey}
              onChange={(event) => setPeriodKey(event.target.value)}
              placeholder="期间（如 FY2025）"
              maxLength={128}
              style={{ width: 160 }}
            />
            <Input
              allowClear
              value={currency}
              onChange={(event) => setCurrency(event.target.value)}
              placeholder="币种（如 CNY）"
              maxLength={8}
              style={{ width: 120 }}
            />
            <Input
              allowClear
              value={consolidationScope}
              onChange={(event) => setConsolidationScope(event.target.value)}
              placeholder="合并口径（可选）"
              maxLength={128}
              style={{ width: 170 }}
            />
            <InputNumber
              min={0}
              max={1000}
              value={sourcePriority}
              onChange={(value) => setSourcePriority(value ?? 0)}
              addonBefore="来源优先级"
              style={{ width: 160 }}
            />
          </Space>
          {unmatchedRequiredMappings.length > 0 ? (
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 12 }}
              message={`有 ${unmatchedRequiredMappings.length} 条必需字段映射未能从当前资料中提取`}
              description={
                <Space direction="vertical" size={2}>
                  {unmatchedRequiredMappings.map((item) => (
                    <Typography.Text key={item.mapping_code ?? item.field_code}>
                      {item.mapping_code ?? item.field_code}｜{item.source_sheet_or_section ?? "未限定工作表"}
                      {item.source_location ? `｜${item.source_location}` : ""}
                      {item.applicable_conditions ? `｜${item.applicable_conditions}` : ""}
                    </Typography.Text>
                  ))}
                </Space>
              }
            />
          ) : null}
          {scopeSuggestions ? (
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 12 }}
              message="资料范围识别建议（尚未确认）"
              description={
                <Space direction="vertical" size={4}>
                  <Typography.Text
                    title={scopeSuggestions.subject_name_candidates
                      .map((item) => item.source_text ?? "")
                      .join("\n---\n")}
                  >
                    被评估单位/评估对象候选：{scopeSuggestions.subject_name_candidates
                      .map((item) =>
                        item.value + "（" + (item.matched_label ?? "主体标签")
                        + "；" + JSON.stringify(item.source_locator ?? {}) + "）",
                      )
                      .join("、") || "未识别"}
                  </Typography.Text>
                  <Typography.Text
                    title={scopeSuggestions.client_name_candidates
                      .map((item) => item.source_text ?? "")
                      .join("\n---\n")}
                  >
                    委托人候选（不得自动作为评估对象）：{scopeSuggestions.client_name_candidates
                      .map((item) =>
                        item.value + "（" + (item.matched_label ?? "委托人标签")
                        + "；" + JSON.stringify(item.source_locator ?? {}) + "）",
                      )
                      .join("、") || "未识别"}
                  </Typography.Text>
                  <Typography.Text
                    title={scopeSuggestions.period_candidates
                      .map((item) => item.source_text ?? "")
                      .join("\n---\n")}
                  >
                    报告期间候选：{scopeSuggestions.period_candidates
                      .map((item) => item.value + "（" + JSON.stringify(item.source_locator ?? {}) + "）")
                      .join("、") || "未识别"}
                  </Typography.Text>
                  <Typography.Text
                    title={scopeSuggestions.valuation_date_candidates
                      .map((item) => item.source_text ?? "")
                      .join("\n---\n")}
                  >
                    评估基准日候选：{scopeSuggestions.valuation_date_candidates.map((item) => item.value).join("、") || "未识别"}
                  </Typography.Text>
                  <Typography.Text
                    title={scopeSuggestions.currency_candidates
                      .map((item) => item.source_text ?? "")
                      .join("\n---\n")}
                  >
                    币种候选：{scopeSuggestions.currency_candidates.map((item) => item.value).join("、") || "未识别"}
                  </Typography.Text>
                  <Typography.Text
                    title={scopeSuggestions.consolidation_scope_candidates
                      .map((item) => item.source_text ?? "")
                      .join("\n---\n")}
                  >
                    合并口径候选：{scopeSuggestions.consolidation_scope_candidates
                      .map((item) => item.value)
                      .join("、") || "未识别"}
                  </Typography.Text>
                  <Button size="small" onClick={applyUniqueScopeSuggestions}>
                    填入唯一范围建议
                  </Button>
                  <Typography.Text type="secondary">
                    以上仅为文本证据推断；不会自动确认事实或主体标识。
                  </Typography.Text>
                </Space>
              }
            />
          ) : null}
          <Space wrap style={{ marginBottom: 12 }}>
          {documents
            .filter((item) => item.parse_status === "parsed")
            .map((document) => (
            <Button
              key={document.document_id}
              size="small"
              icon={<ScanSearch size={13} />}
              loading={working === document.document_id}
              onClick={() => void generate(document)}
            >
              从“{document.filename}”抽取字段
            </Button>
          ))}
          </Space>
        </>
      ) : null}
      <Table
        rowKey="proposal_id"
        size="small"
        loading={loading}
        columns={columns}
        dataSource={items}
        pagination={{ pageSize: 6 }}
        scroll={{ x: 1250 }}
        locale={{ emptyText: "暂无字段抽取提案；请先解析资料并绑定机构标准包。" }}
      />
      <Modal
        title="修订字段抽取提案"
        open={Boolean(editing)}
        onCancel={() => setEditing(undefined)}
        onOk={() => void saveRevision()}
        confirmLoading={Boolean(editing && working === editing.proposal_id)}
        okText="保存修订"
        cancelText="取消"
        destroyOnClose
      >
        <Space direction="vertical" style={{ width: "100%" }} size={10}>
          <Typography.Text type="secondary">
            原始证据定位：{JSON.stringify(editing?.source_locator ?? {})}
          </Typography.Text>
          <Input
            value={revisionValue}
            onChange={(event) => setRevisionValue(event.target.value)}
            placeholder="修订后的候选值"
          />
          <Input
            value={revisionUnit}
            onChange={(event) => setRevisionUnit(event.target.value)}
            placeholder="单位"
          />
          <Input
            value={revisionSubject}
            onChange={(event) => setRevisionSubject(event.target.value)}
            placeholder="对象标识"
          />
          <Input
            value={revisionPeriod}
            onChange={(event) => setRevisionPeriod(event.target.value)}
            placeholder="期间"
          />
          <Input
            value={revisionCurrency}
            onChange={(event) => setRevisionCurrency(event.target.value)}
            placeholder="币种"
          />
          <Input
            value={revisionConsolidation}
            onChange={(event) => setRevisionConsolidation(event.target.value)}
            placeholder="合并口径"
          />
          <InputNumber
            min={0}
            max={1000}
            value={revisionPriority}
            onChange={(value) => setRevisionPriority(value ?? 0)}
            addonBefore="来源优先级"
            style={{ width: "100%" }}
          />
          <Input.TextArea
            rows={3}
            value={revisionRationale}
            onChange={(event) => setRevisionRationale(event.target.value)}
            placeholder="必填：说明修订依据及专业判断"
            maxLength={4000}
          />
        </Space>
      </Modal>
    </Card>
  );
}
