import { useCallback, useEffect, useState } from "react";
import { Alert, Button, Card, DatePicker, Empty, Input, Modal, Space, Table, Tag, message } from "antd";
import type { ColumnsType } from "antd/es/table";
import type { Dayjs } from "dayjs";
import { Plus, RefreshCw } from "lucide-react";
import { assetReviewApi } from "../../api/modules/assetReview";
import type { AssetReviewModelBudget, AssetReviewModelBudgetRevision, AssetReviewModelBudgetSummary } from "../../api/modules/assetReview";

type BudgetRow = AssetReviewModelBudget & { summary: AssetReviewModelBudgetSummary };

function formatTimestamp(value: number): string {
  return new Date(value * 1000).toLocaleDateString();
}

export default function ModelBudgetPanel({ projectId }: { projectId: string }) {
  const [items, setItems] = useState<BudgetRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [currency, setCurrency] = useState("");
  const [amount, setAmount] = useState("");
  const [thresholds, setThresholds] = useState("");
  const [range, setRange] = useState<[Dayjs | null, Dayjs | null]>([null, null]);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyItems, setHistoryItems] = useState<AssetReviewModelBudgetRevision[]>([]);
  const [historyBudget, setHistoryBudget] = useState<BudgetRow | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const result = await assetReviewApi.listModelBudgets(projectId);
      setItems(result.items);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "模型预算加载失败");
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  const create = async () => {
    const [start, end] = range;
    const parsedThresholds = thresholds.split(",").map((value) => Number(value.trim()));
    if (!currency.trim() || !amount.trim() || !start || !end) {
      message.warning("请填写币种、预算金额和完整预算周期");
      return;
    }
    if (parsedThresholds.some((value) => !Number.isFinite(value) || value <= 0 || value > 100)) {
      message.warning("预警阈值必须是 0 到 100 之间的百分比");
      return;
    }
    setSaving(true);
    try {
      await assetReviewApi.createModelBudget(projectId, {
        currency: currency.trim().toUpperCase(),
        budget_amount: amount.trim(),
        period_start: start.startOf("day").unix(),
        period_end: end.add(1, "day").startOf("day").unix(),
        alert_thresholds: parsedThresholds,
        enabled: true,
      });
      message.success("项目预算已创建");
      setAmount("");
      await load();
    } catch (error) {
      message.error(error instanceof Error ? error.message : "创建预算失败，请确认项目管理权限和预算周期");
    } finally {
      setSaving(false);
    }
  };


  const showHistory = async (row: BudgetRow) => {
    setHistoryBudget(row);
    setHistoryOpen(true);
    setHistoryLoading(true);
    try {
      const result = await assetReviewApi.listModelBudgetRevisions(projectId, row.budget_id);
      setHistoryItems(result.items);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "预算历史记录加载失败");
      setHistoryItems([]);
    } finally {
      setHistoryLoading(false);
    }
  };

  const historyColumns: ColumnsType<AssetReviewModelBudgetRevision> = [
    {
      title: "操作",
      dataIndex: "action",
      key: "action",
      render: (action: AssetReviewModelBudgetRevision["action"]) => ({
        created: "创建",
        updated: "修改",
        enabled: "启用",
        disabled: "停用",
      })[action],
    },
    { title: "操作人 ID", dataIndex: "actor_user_id", key: "actor_user_id", width: 100 },
    {
      title: "预算快照",
      key: "snapshot",
      render: (_, row) => {
        const snapshot = row.snapshot;
        return `${snapshot.currency} ${snapshot.budget_amount} · ${formatTimestamp(snapshot.period_start)}—${formatTimestamp(snapshot.period_end - 1)} · 阈值 ${snapshot.alert_thresholds.join("% / ")}%`;
      },
    },
    {
      title: "状态",
      key: "enabled",
      render: (_, row) => <Tag color={row.snapshot.enabled ? "green" : "default"}>{row.snapshot.enabled ? "启用" : "停用"}</Tag>,
    },
    {
      title: "时间",
      dataIndex: "created_at",
      key: "created_at",
      render: (value: number) => new Date(value * 1000).toLocaleString(),
    },
  ];

  const columns: ColumnsType<BudgetRow> = [
    { title: "币种", dataIndex: "currency", key: "currency", width: 80 },
    { title: "预算金额", dataIndex: "budget_amount", key: "budget_amount", align: "right" },
    {
      title: "已使用",
      key: "consumed",
      align: "right",
      render: (_, row) => `${row.currency} ${row.summary.consumed_amount}`,
    },
    {
      title: "剩余预算",
      key: "remaining",
      align: "right",
      render: (_, row) => `${row.currency} ${row.summary.remaining_amount}`,
    },
    {
      title: "使用率",
      key: "ratio",
      align: "right",
      render: (_, row) => (
        <Tag color={row.summary.over_budget ? "red" : "default"}>
          {row.summary.consumption_percent.toFixed(2)}%
        </Tag>
      ),
    },
    {
      title: "已触发阈值",
      key: "thresholds",
      render: (_, row) => row.summary.reached_thresholds.length
        ? row.summary.reached_thresholds.map((value) => `${value}%`).join("、")
        : "暂无",
    },
    {
      title: "预算周期",
      key: "period",
      render: (_, row) => `${formatTimestamp(row.period_start)} — ${formatTimestamp(row.period_end - 1)}`,
    },
    {
      title: "审计",
      key: "history",
      render: (_, row) => <Button size="small" onClick={() => void showHistory(row)}>历史记录</Button>,
    },
  ];

  return (
    <Card
      title="项目模型预算与预警"
      extra={<Button icon={<RefreshCw size={14} />} onClick={() => void load()} loading={loading}>刷新</Button>}
      style={{ marginBottom: 16 }}
    >
      <Alert
        type="info"
        showIcon
        message="预算按项目、币种和自定义时间区间独立核算；阈值目前仅生成可见状态，不发送外部通知，也不会阻断模型调用。只有已成功估算的调用费用计入消耗。"
        style={{ marginBottom: 16 }}
      />
      <Space wrap style={{ width: "100%", marginBottom: 16 }}>
        <Input
          aria-label="预算币种"
          placeholder="币种，如 USD"
          maxLength={3}
          value={currency}
          onChange={(event) => setCurrency(event.target.value)}
          style={{ width: 110 }}
        />
        <Input
          aria-label="预算金额"
          placeholder="预算金额"
          value={amount}
          onChange={(event) => setAmount(event.target.value)}
          style={{ width: 160 }}
        />
        <DatePicker.RangePicker
          value={range}
          onChange={(values) => setRange(values ? [values[0], values[1]] : [null, null])}
          placeholder={["周期开始", "周期结束"]}
        />
        <Input
          aria-label="预算预警阈值"
          placeholder="阈值百分比，例：50,80,100"
          value={thresholds}
          onChange={(event) => setThresholds(event.target.value)}
          style={{ width: 220 }}
        />
        <Button type="primary" icon={<Plus size={14} />} onClick={() => void create()} loading={saving}>
          创建预算
        </Button>
      </Space>
      <Table
        rowKey="budget_id"
        size="small"
        columns={columns}
        dataSource={items}
        loading={loading}
        pagination={{ pageSize: 6 }}
        scroll={{ x: 1000 }}
        locale={{ emptyText: <Empty description="尚未配置项目模型预算" /> }}
      />
      <Modal
        title={historyBudget ? `预算变更历史 · ${historyBudget.currency} ${historyBudget.budget_amount}` : "预算变更历史"}
        open={historyOpen}
        onCancel={() => setHistoryOpen(false)}
        footer={<Button onClick={() => setHistoryOpen(false)}>关闭</Button>}
        width={900}
      >
        <Table
          rowKey="revision_id"
          size="small"
          columns={historyColumns}
          dataSource={historyItems}
          loading={historyLoading}
          pagination={false}
          scroll={{ x: 760 }}
          locale={{ emptyText: <Empty description="暂无预算变更记录" /> }}
        />
      </Modal>
    </Card>
  );
}
