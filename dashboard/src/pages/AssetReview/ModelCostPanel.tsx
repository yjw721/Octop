import { useCallback, useEffect, useState } from "react";
import { Alert, Button, Card, Col, Empty, Row, Statistic, Table, Tag, message } from "antd";
import type { ColumnsType } from "antd/es/table";
import { RefreshCw } from "lucide-react";
import { assetReviewApi } from "../../api/modules/assetReview";
import type { AssetReviewModelCostSummary } from "../../api/modules/assetReview";

type CurrencyCost = AssetReviewModelCostSummary["estimated_by_currency"][number];
type ModelCost = AssetReviewModelCostSummary["estimated_by_model_and_pricing_version"][number];

const statusLabels: Record<string, string> = {
  estimated: "已估算",
  usage_incomplete: "用量不完整",
  pricing_unavailable: "价格不可用",
  not_estimated: "未估算",
};

export default function ModelCostPanel({ projectId }: { projectId: string }) {
  const [summary, setSummary] = useState<AssetReviewModelCostSummary | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const result = await assetReviewApi.getModelInvocationCostSummary(projectId);
      setSummary(result.summary);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "模型成本统计加载失败");
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  const currencyColumns: ColumnsType<CurrencyCost> = [
    { title: "币种", dataIndex: "currency", key: "currency", width: 100 },
    { title: "已估算调用数", dataIndex: "invocation_count", key: "invocation_count", align: "right" },
    {
      title: "估算金额",
      dataIndex: "total_cost",
      key: "total_cost",
      align: "right",
      render: (value: string, row) => `${row.currency} ${value}`,
    },
  ];

  const modelColumns: ColumnsType<ModelCost> = [
    { title: "模型引用", dataIndex: "model_ref", key: "model_ref", ellipsis: true },
    { title: "价格版本", dataIndex: "pricing_version", key: "pricing_version" },
    { title: "币种", dataIndex: "currency", key: "currency", width: 90 },
    { title: "调用数", dataIndex: "invocation_count", key: "invocation_count", align: "right" },
    {
      title: "估算金额",
      dataIndex: "total_cost",
      key: "total_cost",
      align: "right",
      render: (value: string, row) => `${row.currency} ${value}`,
    },
  ];

  const statusCounts = summary?.pricing_status_counts ?? {};

  return (
    <Card
      title="模型成本管理"
      extra={<Button icon={<RefreshCw size={14} />} onClick={() => void load()} loading={loading}>刷新</Button>}
      style={{ marginBottom: 16 }}
      loading={loading && !summary}
    >
      <Alert
        type="info"
        showIcon
        message="以下金额为系统按已配置价格和 Token 用量计算的估算值，不代表模型供应商账单或实际结算金额。不同币种分别统计，不进行汇率换算或跨币种合计。"
        style={{ marginBottom: 16 }}
      />
      <Row gutter={[12, 12]} style={{ marginBottom: 16 }}>
        {Object.entries(statusLabels).map(([status, label]) => (
          <Col xs={12} sm={6} key={status}>
            <Card size="small">
              <Statistic title={label} value={statusCounts[status] ?? 0} />
            </Card>
          </Col>
        ))}
      </Row>
      <Card size="small" title="按币种汇总" style={{ marginBottom: 16 }}>
        <Table
          rowKey="currency"
          size="small"
          columns={currencyColumns}
          dataSource={summary?.estimated_by_currency ?? []}
          pagination={false}
          locale={{ emptyText: <Empty description="当前没有可汇总的成本估算" /> }}
        />
      </Card>
      <Card size="small" title="按模型及价格版本汇总">
        <Table
          rowKey={(row) => `${row.currency}:${row.model_ref}:${row.pricing_version}`}
          size="small"
          columns={modelColumns}
          dataSource={summary?.estimated_by_model_and_pricing_version ?? []}
          pagination={{ pageSize: 8 }}
          scroll={{ x: 760 }}
          locale={{ emptyText: <Empty description="暂无模型价格版本成本记录" /> }}
        />
      </Card>
      {summary ? (
        <div style={{ marginTop: 12 }}>
          <Tag color="default">项目级统计</Tag>
          <span style={{ color: "var(--ant-color-text-secondary)", fontSize: 12 }}>
            {summary.billing_notice}
          </span>
        </div>
      ) : null}
    </Card>
  );
}
