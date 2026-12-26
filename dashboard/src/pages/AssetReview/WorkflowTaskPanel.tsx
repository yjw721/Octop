import { useCallback, useEffect, useState } from "react";
import { Button, Card, Input, Select, Space, Table, Tag, Typography, message } from "antd";
import type { ColumnsType } from "antd/es/table";

import {
  assetReviewApi,
  type AssetReviewWorkflowRecoveryAnalysis,
  type AssetReviewWorkflowRecoveryApproval,
  type AssetReviewWorkflowRun,
  type AssetReviewWorkflowRunSummary,
} from "../../api/modules/assetReview";

type Props = { projectId: string };

const statusLabels: Record<string, string> = {
  queued: "排队中",
  running: "执行中",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
};

const statusColors: Record<string, string> = {
  queued: "default",
  running: "processing",
  succeeded: "success",
  failed: "error",
  cancelled: "warning",
};

function formatTimestamp(value?: number | null) {
  if (!value) return "—";
  return new Date(value * 1000).toLocaleString();
}

export default function WorkflowTaskPanel({ projectId }: Props) {
  const [items, setItems] = useState<AssetReviewWorkflowRunSummary[]>([]);
  const [details, setDetails] = useState<Record<string, AssetReviewWorkflowRun>>({});
  const [recoveryAnalyses, setRecoveryAnalyses] = useState<
    Record<string, AssetReviewWorkflowRecoveryAnalysis>
  >({});
  const [recoveryApprovals, setRecoveryApprovals] = useState<
    Record<string, AssetReviewWorkflowRecoveryApproval[]>
  >({});
  const [recoveryCanRequest, setRecoveryCanRequest] = useState<Record<string, boolean>>({});

  const [recoveryRationales, setRecoveryRationales] = useState<Record<string, string>>({});
  const [recoveryDecisionComments, setRecoveryDecisionComments] = useState<
    Record<string, string>
  >({});
  const [expanded, setExpanded] = useState<string[]>([]);
  const [status, setStatus] = useState<string>();
  const [page, setPage] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const pageSize = 20;

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const result = await assetReviewApi.listWorkflowRuns(
        projectId,
        status,
        pageSize,
        page * pageSize,
      );
      setItems(result.items);
      setHasMore(result.has_more);
      setExpanded([]);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "Agent任务列表加载失败");
    } finally {
      setLoading(false);
    }
  }, [projectId, status, page]);

  useEffect(() => { void load(); }, [load]);

  const toggleDetail = async (runId: string, isExpanded: boolean) => {
    setExpanded((current) => isExpanded
      ? [...current, runId]
      : current.filter((item) => item !== runId));
    if (!isExpanded || details[runId]) return;
    try {
      const result = await assetReviewApi.getWorkflowRun(runId);
      setDetails((current) => ({ ...current, [runId]: result.run }));
    } catch (error) {
      message.error(error instanceof Error ? error.message : "任务执行详情加载失败");
      setExpanded((current) => current.filter((item) => item !== runId));
    }
  };

  const retryRun = async (runId: string) => {
    try {
      const result = await assetReviewApi.retryWorkflowRun(runId);
      setDetails((current) => ({ ...current, [runId]: result.run }));
      message.success("已提交人工重试，任务重新进入队列");
      await load();
    } catch (error) {
      message.error(error instanceof Error ? error.message : "任务重试失败");
    }
  };

  const loadRecoveryApprovals = async (runId: string) => {
    const result = await assetReviewApi.listWorkflowRecoveryApprovals(runId);
    setRecoveryApprovals((current) => ({ ...current, [runId]: result.items }));
    setRecoveryCanRequest((current) => ({ ...current, [runId]: result.can_request }));
  };

  const analyzeRecovery = async (runId: string) => {
    try {
      const result = await assetReviewApi.analyzeWorkflowRunRecovery(runId);
      setRecoveryAnalyses((current) => ({ ...current, [runId]: result.analysis }));
      await loadRecoveryApprovals(runId);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "恢复影响分析失败");
    }
  };

  const requestRecoveryApproval = async (runId: string) => {
    try {
      const rationale = (recoveryRationales[runId] ?? "").trim();
      const result = await assetReviewApi.requestWorkflowRecoveryApproval(runId, rationale);
      setRecoveryApprovals((current) => ({
        ...current,
        [runId]: [
          { ...result.approval, can_decide: false },
          ...(current[runId] ?? []),
        ],
      }));
      setRecoveryRationales((current) => ({ ...current, [runId]: "" }));
      message.success("人工复核申请已提交；工作流不会自动重放");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "提交人工复核申请失败");
    }
  };

  const decideRecoveryApproval = async (
    runId: string,
    approvalId: string,
    decision: "approved" | "rejected",
  ) => {
    try {
      const comment = (recoveryDecisionComments[approvalId] ?? "").trim();
      const result = await assetReviewApi.decideWorkflowRecoveryApproval(
        approvalId,
        decision,
        comment,
      );
      setRecoveryApprovals((current) => ({
        ...current,
        [runId]: (current[runId] ?? []).map((item) =>
          item.approval_id === approvalId ? result.approval : item,
        ),
      }));
      setRecoveryDecisionComments((current) => ({ ...current, [approvalId]: "" }));
      message.success(decision === "approved" ? "已记录人工审批结论" : "已记录驳回结论");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "审批操作失败");
    }
  };

  const columns: ColumnsType<AssetReviewWorkflowRunSummary> = [
    {
      title: "任务类型",
      dataIndex: "workflow_id",
      key: "workflow_id",
      render: (value: string) => <Typography.Text strong>{value}</Typography.Text>,
    },
    {
      title: "状态",
      dataIndex: "status",
      key: "status",
      width: 100,
      render: (value: string) => (
        <Tag color={statusColors[value] ?? "default"}>{statusLabels[value] ?? value}</Tag>
      ),
    },
    {
      title: "节点进度",
      key: "progress",
      width: 150,
      render: (_, row) => `${row.succeeded_nodes}/${row.node_count} 完成 · ${row.failed_nodes} 失败`,
    },
    {
      title: "创建时间",
      dataIndex: "created_at",
      key: "created_at",
      width: 180,
      render: (value: number) => formatTimestamp(value),
    },
    {
      title: "最近事件",
      dataIndex: "latest_event_at",
      key: "latest_event_at",
      width: 180,
      render: (value: number | null) => formatTimestamp(value),
    },
  ];

  return (
    <Card
      size="small"
      title="Agent后台任务"
      extra={(
        <Space wrap>
          <Select
            allowClear
            placeholder="全部状态"
            style={{ width: 130 }}
            value={status}
            options={Object.entries(statusLabels).map(([value, label]) => ({ value, label }))}
            onChange={(value) => { setPage(0); setStatus(value); }}
          />
          <Button size="small" onClick={() => void load()}>刷新</Button>
        </Space>
      )}
      style={{ marginBottom: 16 }}
    >
      <Table
        rowKey="run_id"
        size="small"
        loading={loading}
        columns={columns}
        dataSource={items}
        pagination={false}
        expandable={{
          expandedRowKeys: expanded,
          onExpand: (open, row) => { void toggleDetail(row.run_id, open); },
          expandedRowRender: (row) => {
            const detail = details[row.run_id];
            if (!detail) return <Typography.Text type="secondary">正在加载执行明细…</Typography.Text>;
            return (
              <Space direction="vertical" style={{ width: "100%" }} size={8}>
                <Typography.Text type="secondary">
                  任务 ID：{detail.run_id} · 创建人用户 ID：{detail.created_by}
                </Typography.Text>
                {detail.status === "failed" && detail.nodes.length === 1 && (
                  <Space>
                    <Typography.Text type="secondary">单节点失败任务可申请人工重试；操作权限由服务端校验。</Typography.Text>
                    <Button size="small" danger onClick={() => void retryRun(detail.run_id)}>
                      人工重试
                    </Button>
                  </Space>
                )}
                {detail.status === "failed" && detail.nodes.length > 1 && (
                  <Space wrap>
                    <Typography.Text type="secondary">
                      多节点任务需先评估上游失败对下游节点及业务副作用的影响。
                    </Typography.Text>
                    <Button size="small" onClick={() => void analyzeRecovery(detail.run_id)}>
                      恢复影响分析
                    </Button>
                  </Space>
                )}
                {recoveryAnalyses[detail.run_id] && (
                  <Card size="small" title="恢复影响分析（只读）">
                    <Space direction="vertical" size={4} style={{ width: "100%" }}>
                      <Typography.Text>
                        失败节点：{recoveryAnalyses[detail.run_id].failed_node_ids.join("、") || "无"}
                      </Typography.Text>
                      <Typography.Text>
                        受影响节点：{recoveryAnalyses[detail.run_id].affected_node_ids.join("、") || "无"}
                      </Typography.Text>
                      <Typography.Text>
                        可供人工评估的待执行节点：
                        {recoveryAnalyses[detail.run_id].candidate_pending_node_ids.join("、")
                          || "无"}
                      </Typography.Text>
                      <Typography.Text>
                        阻断节点：{recoveryAnalyses[detail.run_id].blocked_downstream_nodes
                          .map((node) => `${node.node_id}（${node.status}）`).join("、") || "无"}
                      </Typography.Text>
                      <Typography.Text>
                        不受影响节点：
                        {recoveryAnalyses[detail.run_id].unaffected_node_ids.join("、") || "无"}
                      </Typography.Text>
                      <Typography.Text>
                        副作用策略阻断节点：
                        {recoveryAnalyses[detail.run_id].policy_blocked_node_ids.join("、") || "无"}
                      </Typography.Text>
                      {recoveryAnalyses[detail.run_id].node_recovery_policies.map((policy) => (
                        <Typography.Text key={policy.node_id} type="secondary">
                          {policy.node_id}：{policy.side_effect_class} / {policy.replay_assessment}
                        </Typography.Text>
                      ))}
                      <Typography.Text type="warning">
                        必须经过人工审批；系统不会自动重放或重置节点。
                      </Typography.Text>
                    </Space>
                    <Typography.Text strong>人工复核与审批记录</Typography.Text>
                    {recoveryCanRequest[detail.run_id] && (
                      <>
                        <Input.TextArea
                          rows={2}
                          maxLength={4000}
                          value={recoveryRationales[detail.run_id] ?? ""}
                          onChange={(event) =>
                            setRecoveryRationales((current) => ({
                              ...current,
                              [detail.run_id]: event.target.value,
                            }))
                          }
                          placeholder="说明需要人工核查的恢复原因与业务影响"
                        />
                        <Button
                          size="small"
                          disabled={
                            !(recoveryRationales[detail.run_id] ?? "").trim()
                            || (recoveryApprovals[detail.run_id] ?? []).some(
                              (item) => item.status === "pending",
                            )
                          }
                          onClick={() => void requestRecoveryApproval(detail.run_id)}
                        >
                          提交人工复核申请
                        </Button>
                      </>
                    )}
                    {(recoveryApprovals[detail.run_id] ?? []).map((approval) => (
                      <Card key={approval.approval_id} size="small">
                        <Space direction="vertical" size={4} style={{ width: "100%" }}>
                          <Space wrap>
                            <Tag color={
                              approval.status === "approved"
                                ? "success"
                                : approval.status === "rejected"
                                  ? "error"
                                  : "processing"
                            }>
                              {approval.status === "approved"
                                ? "已审批"
                                : approval.status === "rejected"
                                  ? "已驳回"
                                  : "待审批"}
                            </Tag>
                            <Typography.Text type="secondary">
                              申请人 ID：{approval.requested_by}
                            </Typography.Text>
                          </Space>
                          <Typography.Text>{approval.rationale}</Typography.Text>
                          {approval.decision_comment && (
                            <Typography.Text type="secondary">
                              审批意见：{approval.decision_comment}
                            </Typography.Text>
                          )}
                          {approval.status === "pending" && approval.can_decide && (
                            <>
                              <Input
                                value={recoveryDecisionComments[approval.approval_id] ?? ""}
                                maxLength={4000}
                                onChange={(event) =>
                                  setRecoveryDecisionComments((current) => ({
                                    ...current,
                                    [approval.approval_id]: event.target.value,
                                  }))
                                }
                                placeholder="填写审批意见；驳回时必填"
                              />
                              <Space>
                                <Button
                                  size="small"
                                  type="primary"
                                  onClick={() =>
                                    void decideRecoveryApproval(
                                      detail.run_id,
                                      approval.approval_id,
                                      "approved",
                                    )
                                  }
                                >
                                  同意并记录
                                </Button>
                                <Button
                                  size="small"
                                  danger
                                  disabled={
                                    !(recoveryDecisionComments[approval.approval_id] ?? "").trim()
                                  }
                                  onClick={() =>
                                    void decideRecoveryApproval(
                                      detail.run_id,
                                      approval.approval_id,
                                      "rejected",
                                    )
                                  }
                                >
                                  驳回
                                </Button>
                              </Space>
                            </>
                          )}
                        </Space>
                      </Card>
                    ))}
                    <Typography.Text type="warning">
                      审批只记录人工复核结论，不构成节点重放授权，也不会触发任务执行。
                    </Typography.Text>
                  </Card>
                )}
                <Table
                  size="small"
                  rowKey="node_execution_id"
                  pagination={false}
                  dataSource={detail.nodes}
                  columns={[
                    { title: "节点", dataIndex: "node_id", key: "node_id" },
                    { title: "Agent类型", dataIndex: "agent_type", key: "agent_type" },
                    {
                      title: "状态",
                      dataIndex: "status",
                      key: "status",
                      render: (value: string) => (
                        <Tag color={statusColors[value] ?? "default"}>{statusLabels[value] ?? value}</Tag>
                      ),
                    },
                    { title: "尝试次数", dataIndex: "attempts", key: "attempts", width: 90 },
                    {
                      title: "失败原因",
                      dataIndex: "error_text",
                      key: "error_text",
                      render: (value?: string) => value || "—",
                    },
                  ]}
                />
                <Table
                  size="small"
                  rowKey="event_id"
                  pagination={false}
                  dataSource={detail.events}
                  columns={[
                    { title: "事件", dataIndex: "event_type", key: "event_type" },
                    { title: "执行主体", dataIndex: "actor", key: "actor" },
                    {
                      title: "时间",
                      dataIndex: "created_at",
                      key: "created_at",
                      render: (value: number) => formatTimestamp(value),
                    },
                  ]}
                />
              </Space>
            );
          },
        }}
      />
      <Space style={{ marginTop: 12 }}>
        <Button size="small" disabled={page === 0 || loading} onClick={() => setPage((value) => Math.max(0, value - 1))}>
          上一页
        </Button>
        <Typography.Text type="secondary">第 {page + 1} 页</Typography.Text>
        <Button size="small" disabled={!hasMore || loading} onClick={() => setPage((value) => value + 1)}>
          下一页
        </Button>
      </Space>
    </Card>
  );
}
