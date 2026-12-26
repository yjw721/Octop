import { useCallback, useEffect, useState } from "react";
import { Alert, Button, Card, Descriptions, Empty, Modal, Space, Table, Tag, Typography, message } from "antd";
import type { ColumnsType } from "antd/es/table";
import { RefreshCw } from "lucide-react";
import { assetReviewApi } from "../../api/modules/assetReview";
import type { AssetReviewWorkflowRun } from "../../api/modules/assetReview";

const statusLabels: Record<string, string> = {
  queued: "排队中",
  running: "执行中",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
  pending: "待执行",
  retry_wait: "等待重试",
  skipped: "已跳过",
};

function statusColor(status: string): string {
  if (status === "succeeded") return "success";
  if (status === "failed") return "error";
  if (status === "running") return "processing";
  if (status === "retry_wait") return "warning";
  if (status === "cancelled" || status === "skipped") return "default";
  return "blue";
}

export default function WorkflowRunsPanel({
  projectId,
  canCancel,
}: {
  projectId: string;
  canCancel: boolean;
}) {
  const [items, setItems] = useState<AssetReviewWorkflowRun[]>([]);
  const [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState<AssetReviewWorkflowRun>();
  const [cancelling, setCancelling] = useState<string>();

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const result = await assetReviewApi.listWorkflowRuns(projectId);
      setItems(result.items);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "Agent 任务列表加载失败");
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  const cancel = async (run: AssetReviewWorkflowRun) => {
    setCancelling(run.run_id);
    try {
      const result = await assetReviewApi.cancelWorkflowRun(run.run_id);
      setSelected(result.run);
      message.success("任务已取消");
      await load();
    } catch (error) {
      message.error(error instanceof Error ? error.message : "取消任务失败");
    } finally {
      setCancelling(undefined);
    }
  };

  const columns: ColumnsType<AssetReviewWorkflowRun> = [
    {
      title: "工作流",
      dataIndex: "workflow_id",
      key: "workflow_id",
      render: (value: string, record) => (
        <Button type="link" style={{ padding: 0 }} onClick={() => setSelected(record)}>
          {value}
        </Button>
      ),
    },
    {
      title: "运行状态",
      dataIndex: "status",
      key: "status",
      render: (value: string) => <Tag color={statusColor(value)}>{statusLabels[value] ?? value}</Tag>,
    },
    {
      title: "节点进度",
      key: "progress",
      render: (_, record) => {
        const succeeded = record.nodes.filter((node) => node.status === "succeeded").length;
        return `${succeeded}/${record.nodes.length}`;
      },
    },
    {
      title: "创建时间",
      dataIndex: "created_at",
      key: "created_at",
      render: (value: number) => new Date(value * 1000).toLocaleString(),
    },
    {
      title: "操作",
      key: "actions",
      render: (_, record) => (
        <Space>
          <Button size="small" onClick={() => setSelected(record)}>详情</Button>
          {canCancel && ["queued", "running"].includes(record.status) ? (
            <Button
              size="small"
              danger
              loading={cancelling === record.run_id}
              onClick={() => void cancel(record)}
            >
              取消
            </Button>
          ) : null}
        </Space>
      ),
    },
  ];

  return (
    <>
      <Card
        title="Agent 任务中心"
        extra={<Button icon={<RefreshCw size={14} />} onClick={() => void load()} loading={loading}>刷新</Button>}
      >
        <Alert
          type="info"
          showIcon
          message="持久化工作流任务"
          description="展示本项目已登记的 Agent 工作流、节点状态、重试次数和执行事件。实际任务由服务端 Worker 根据已注册 Agent 类型执行。"
          style={{ marginBottom: 12 }}
        />
        <Table
          rowKey="run_id"
          size="small"
          loading={loading}
          columns={columns}
          dataSource={items}
          pagination={{ pageSize: 8 }}
          scroll={{ x: 900 }}
          locale={{ emptyText: <Empty description="当前项目暂无 Agent 工作流任务" /> }}
        />
      </Card>
      <Modal
        title={selected ? `工作流执行详情 · ${selected.workflow_id}` : "工作流执行详情"}
        open={Boolean(selected)}
        onCancel={() => setSelected(undefined)}
        footer={<Button onClick={() => setSelected(undefined)}>关闭</Button>}
        width={980}
        destroyOnClose
      >
        {selected ? (
          <Space direction="vertical" size={12} style={{ width: "100%" }}>
            <Descriptions size="small" column={2} bordered>
              <Descriptions.Item label="运行 ID">{selected.run_id}</Descriptions.Item>
              <Descriptions.Item label="状态">
                <Tag color={statusColor(selected.status)}>{statusLabels[selected.status] ?? selected.status}</Tag>
              </Descriptions.Item>
              <Descriptions.Item label="创建人">{selected.created_by}</Descriptions.Item>
              <Descriptions.Item label="报告 ID">{selected.report_id || "—"}</Descriptions.Item>
            </Descriptions>
            <Typography.Title level={5}>节点执行</Typography.Title>
            {selected.nodes.map((node) => (
              <Card size="small" key={node.node_execution_id}>
                <Space wrap style={{ width: "100%", justifyContent: "space-between" }}>
                  <Typography.Text strong>{node.node_id}</Typography.Text>
                  <Tag>{node.agent_type}</Tag>
                  <Tag color={statusColor(node.status)}>{statusLabels[node.status] ?? node.status}</Tag>
                  <Typography.Text type="secondary">尝试 {node.attempts}/{node.max_attempts}</Typography.Text>
                </Space>
                <Typography.Text type="secondary">依赖：{node.depends_on.join("、") || "无"}</Typography.Text>
                {node.error_text ? <Alert type="error" message={node.error_text} style={{ marginTop: 8 }} /> : null}
              </Card>
            ))}
            <Typography.Title level={5}>执行事件</Typography.Title>
            {selected.events.length ? selected.events.map((event, index) => (
              <Card size="small" key={String(event.event_id || index)}>
                <Space wrap>
                  <Tag>{String(event.event_type || "event")}</Tag>
                  <Typography.Text type="secondary">{new Date(Number(event.created_at || 0) * 1000).toLocaleString()}</Typography.Text>
                </Space>
                <pre style={{ whiteSpace: "pre-wrap", margin: "8px 0 0" }}>
                  {JSON.stringify(event.payload || {}, null, 2)}
                </pre>
              </Card>
            )) : <Empty description="暂无执行事件" />}
          </Space>
        ) : null}
      </Modal>
    </>
  );
}
