import { useCallback, useEffect, useState } from "react";
import { Alert, Button, Card, Col, DatePicker, Empty, Row, Select, Space, Statistic, Table, Tag, message } from "antd";
import type { ColumnsType } from "antd/es/table";
import type { Dayjs } from "dayjs";
import { RefreshCw } from "lucide-react";
import { assetReviewApi } from "../../api/modules/assetReview";
import ModelBudgetPanel from "./ModelBudgetPanel";
import type { AssetReviewModelCostSummary, AssetReviewReport } from "../../api/modules/assetReview";

type CurrencyCost = AssetReviewModelCostSummary["estimated_by_currency"][number];
type ModelCost = AssetReviewModelCostSummary["estimated_by_model_and_pricing_version"][number];
type WorkflowCost = AssetReviewModelCostSummary["estimated_by_workflow_run_and_operation"][number];
type AgentNodeCost = AssetReviewModelCostSummary["estimated_by_agent_node"][number];
type OperationCost = AssetReviewModelCostSummary["estimated_by_operation"][number];

const statusLabels: Record<string, string> = {
  estimated: "已估算",
  usage_incomplete: "用量不完整",
  pricing_unavailable: "价格不可用",
  not_estimated: "未估算",
};

export default function ModelCostPanel({ projectId }: { projectId: string }) {
  const [summary, setSummary] = useState<AssetReviewModelCostSummary | null>(null);
  const [reports, setReports] = useState<AssetReviewReport[]>([]);
  const [reportId, setReportId] = useState<string>();
  const [dateRange, setDateRange] = useState<[Dayjs | null, Dayjs | null]>([null, null]);
  const [loading, setLoading] = useState(false);
  const [reportsLoading, setReportsLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [start, end] = dateRange;
      const result = await assetReviewApi.getModelInvocationCostSummary(projectId, {
        reportId,
        createdAfter: start ? start.startOf("day").unix() : undefined,
        createdBefore: end ? end.add(1, "day").startOf("day").unix() : undefined,
      });
      setSummary(result.summary);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "模型成本统计加载失败");
    } finally {
      setLoading(false);
    }
  }, [dateRange, projectId, reportId]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    let active = true;
    setReportsLoading(true);
    assetReviewApi.listReports(projectId)
      .then((result) => {
        if (active) setReports(result.items);
      })
      .catch((error) => {
        if (active) message.error(error instanceof Error ? error.message : "报告列表加载失败");
      })
      .finally(() => {
        if (active) setReportsLoading(false);
      });
    return () => {
      active = false;
    };
  }, [projectId]);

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

  const workflowColumns: ColumnsType<WorkflowCost> = [
    {
      title: "工作流运行 ID",
      dataIndex: "workflow_run_id",
      key: "workflow_run_id",
      ellipsis: true,
      render: (value: string | null) => value || "直接调用（无工作流）",
    },
    { title: "操作", dataIndex: "operation", key: "operation" },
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

  const agentNodeColumns: ColumnsType<AgentNodeCost> = [
    { title: "Agent 类型", dataIndex: "agent_type", key: "agent_type", render: (value: string | null) => value || "非工作流调用" },
    { title: "节点标识", dataIndex: "node_id", key: "node_id", render: (value: string | null) => value || "—" },
    { title: "节点执行 ID", dataIndex: "node_execution_id", key: "node_execution_id", ellipsis: true, render: (value: string | null) => value || "—" },
    { title: "模型引用", dataIndex: "model_ref", key: "model_ref", ellipsis: true },
    { title: "价格版本", dataIndex: "pricing_version", key: "pricing_version" },
    { title: "操作", dataIndex: "operation", key: "operation" },
    { title: "币种", dataIndex: "currency", key: "currency", width: 90 },
    { title: "调用数", dataIndex: "invocation_count", key: "invocation_count", align: "right" },
    { title: "估算金额", dataIndex: "total_cost", key: "total_cost", align: "right", render: (value: string, row) => `${row.currency} ${value}` },
  ];

  const operationColumns: ColumnsType<OperationCost> = [
    { title: "操作类型", dataIndex: "operation", key: "operation" },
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
    <>
    <ModelBudgetPanel projectId={projectId} />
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
      <Space wrap style={{ marginBottom: 16, width: "100%" }}>
        <Select
          allowClear
          showSearch
          optionFilterProp="label"
          placeholder="全部报告"
          style={{ minWidth: 240 }}
          loading={reportsLoading}
          value={reportId}
          onChange={setReportId}
          options={reports.map((report) => ({
            value: report.report_id,
            label: `${report.template_name} · V${report.version} · ${report.report_id}`,
          }))}
        />
        <DatePicker.RangePicker
          allowClear
          value={dateRange}
          onChange={(values) => setDateRange(values ? [values[0], values[1]] : [null, null])}
          placeholder={["开始日期", "结束日期"]}
        />
        <Button type="primary" onClick={() => void load()} loading={loading}>应用筛选</Button>
        <Button
          onClick={() => {
            setReportId(undefined);
            setDateRange([null, null]);
          }}
        >
          清除筛选
        </Button>
      </Space>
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
          locale={{ emptyText: <Empty description="当前筛选条件下没有可汇总的成本估算" /> }}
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
      <Card size="small" title="按 Agent 工作流运行归集" style={{ marginTop: 16 }}>
        <Table
          rowKey={(row) => `${row.currency}:${row.workflow_run_id ?? "direct"}:${row.operation}`}
          size="small"
          columns={workflowColumns}
          dataSource={summary?.estimated_by_workflow_run_and_operation ?? []}
          pagination={{ pageSize: 8 }}
          scroll={{ x: 760 }}
          locale={{ emptyText: <Empty description="当前筛选条件下暂无工作流成本记录" /> }}
        />
      </Card>
      <Card size="small" title="按 Agent 节点归集" style={{ marginTop: 16 }}>
        <Table
          rowKey={(row) => [row.currency, row.workflow_run_id ?? "direct", row.node_execution_id ?? "no-node", row.model_ref, row.pricing_version, row.operation].join(":")}
          size="small"
          columns={agentNodeColumns}
          dataSource={summary?.estimated_by_agent_node ?? []}
          pagination={{ pageSize: 8 }}
          scroll={{ x: 1100 }}
          locale={{ emptyText: <Empty description="当前筛选条件下暂无 Agent 节点成本记录" /> }}
        />
      </Card>
      <Card size="small" title="按操作类型归集" style={{ marginTop: 16 }}>
        <Table
          rowKey={(row) => `${row.currency}:${row.operation}`}
          size="small"
          columns={operationColumns}
          dataSource={summary?.estimated_by_operation ?? []}
          pagination={{ pageSize: 8 }}
          locale={{ emptyText: <Empty description="当前筛选条件下暂无操作成本记录" /> }}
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
    </>
  );
}
