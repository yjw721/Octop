import { useCallback, useEffect, useState } from "react";
import { Button, Card, Empty, Table, Tag, message } from "antd";
import type { ColumnsType } from "antd/es/table";
import { RefreshCw } from "lucide-react";
import { assetReviewApi } from "../../api/modules/assetReview";
import type { AssetReviewModelInvocation } from "../../api/modules/assetReview";

const statusLabel: Record<AssetReviewModelInvocation["status"], string> = {
  succeeded: "成功",
  failed: "失败",
  timed_out: "超时",
};

export default function ModelUsagePanel({ projectId }: { projectId: string }) {
  const [items, setItems] = useState<AssetReviewModelInvocation[]>([]);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const result = await assetReviewApi.listModelInvocations(projectId);
      setItems(result.items);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "模型调用记录加载失败");
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  const columns: ColumnsType<AssetReviewModelInvocation> = [
    {
      title: "调用时间",
      dataIndex: "created_at",
      key: "created_at",
      render: (value: number) => new Date(value * 1000).toLocaleString(),
    },
    { title: "模型", dataIndex: "model_ref", key: "model_ref", ellipsis: true },
    { title: "操作", dataIndex: "operation", key: "operation" },
    {
      title: "状态",
      dataIndex: "status",
      key: "status",
      render: (value: AssetReviewModelInvocation["status"]) => (
        <Tag color={value === "succeeded" ? "success" : "error"}>{statusLabel[value]}</Tag>
      ),
    },
    {
      title: "耗时",
      dataIndex: "latency_ms",
      key: "latency_ms",
      render: (value: number) => `${(value / 1000).toFixed(2)} s`,
    },
    { title: "输入 Token", dataIndex: "input_tokens", key: "input_tokens", align: "right" },
    { title: "输出 Token", dataIndex: "output_tokens", key: "output_tokens", align: "right" },
    { title: "总 Token", dataIndex: "total_tokens", key: "total_tokens", align: "right" },
    {
      title: "异常类别",
      dataIndex: "error_category",
      key: "error_category",
      render: (value: string) => value || "—",
    },
  ];

  return (
    <Card
      title="模型调用审计"
      extra={<Button icon={<RefreshCw size={14} />} onClick={() => void load()} loading={loading}>刷新</Button>}
    >
      <Table
        rowKey="invocation_id"
        size="small"
        loading={loading}
        columns={columns}
        dataSource={items}
        pagination={{ pageSize: 10 }}
        scroll={{ x: 1050 }}
        locale={{ emptyText: <Empty description="暂无模型调用记录" /> }}
      />
    </Card>
  );
}
