import { useCallback, useEffect, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Col,
  Input,
  InputNumber,
  Modal,
  Row,
  Select,
  Space,
  Statistic,
  Table,
  Tag,
  Typography,
  message,
} from "antd";
import { assetReviewApi } from "../../api/modules/assetReview";
import type {
  AssetReviewBillingNotification,
  AssetReviewBillingNotificationDeliverySummary,
  AssetReviewBillingNotificationEvent,
  AssetReviewBillingSlaNotificationRule,
} from "../../api/modules/assetReview";

const { TextArea } = Input;

export default function BillingSlaNotificationPanel({ projectId }: { projectId: string }) {
  const [rules, setRules] = useState<AssetReviewBillingSlaNotificationRule[]>([]);
  const [notifications, setNotifications] = useState<AssetReviewBillingNotification[]>([]);
  const [deliverySummary, setDeliverySummary] =
    useState<AssetReviewBillingNotificationDeliverySummary | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [evaluating, setEvaluating] = useState(false);
  const [taskType, setTaskType] = useState("");
  const [triggerType, setTriggerType] = useState<"before_due" | "after_due">("before_due");
  const [thresholdSeconds, setThresholdSeconds] = useState<number | null>(900);
  const [escalationLevel, setEscalationLevel] = useState<number | null>(0);
  const [recipientStrategy, setRecipientStrategy] = useState<
    "assignee" | "project_owner" | "project_role" | "explicit_user"
  >("assignee");
  const [recipientRole, setRecipientRole] = useState("");
  const [recipientUserId, setRecipientUserId] = useState<number | null>(null);
  const [channelKey, setChannelKey] = useState("internal.inbox");
  const [configText, setConfigText] = useState("{}");
  const [selectedRuleId, setSelectedRuleId] = useState<string>();
  const [selectedNotification, setSelectedNotification] = useState<string>();
  const [events, setEvents] = useState<AssetReviewBillingNotificationEvent[]>([]);
  const [eventsOpen, setEventsOpen] = useState(false);
  const [eventsLoading, setEventsLoading] = useState(false);
  const [replayNotification, setReplayNotification] = useState<AssetReviewBillingNotification | null>(null);
  const [replayRationale, setReplayRationale] = useState("");
  const [replaying, setReplaying] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [ruleResult, notificationResult, summaryResult] = await Promise.all([
        assetReviewApi.listBillingSlaNotificationRules(projectId, { limit: 200 }),
        assetReviewApi.listBillingNotifications(projectId, { limit: 50 }),
        assetReviewApi.getBillingNotificationDeliverySummary(projectId),
      ]);
      setRules(ruleResult.items);
      setNotifications(notificationResult.items);
      setDeliverySummary(summaryResult);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "SLA 通知配置加载失败");
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  const resetForm = () => {
    setSelectedRuleId(undefined);
    setTaskType("");
    setTriggerType("before_due");
    setThresholdSeconds(900);
    setEscalationLevel(0);
    setRecipientStrategy("assignee");
    setRecipientRole("");
    setRecipientUserId(null);
    setChannelKey("internal.inbox");
    setConfigText("{}");
  };

  const editRule = (rule: AssetReviewBillingSlaNotificationRule) => {
    setSelectedRuleId(rule.rule_id);
    setTaskType(rule.task_type);
    setTriggerType(rule.trigger_type);
    setThresholdSeconds(rule.threshold_seconds);
    setEscalationLevel(rule.escalation_level);
    setRecipientStrategy(rule.recipient_strategy);
    setRecipientRole(rule.recipient_role ?? "");
    setRecipientUserId(rule.recipient_user_id ?? null);
    setChannelKey(rule.channel_key);
    setConfigText(JSON.stringify(rule.config ?? {}, null, 2));
  };

  const save = async () => {
    if (!taskType.trim() || thresholdSeconds === null || escalationLevel === null || !channelKey.trim()) {
      message.warning("请完整填写任务类型、阈值、升级级别和渠道标识");
      return;
    }
    let config: Record<string, unknown>;
    try {
      const parsed: unknown = JSON.parse(configText || "{}");
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        throw new Error("配置必须是 JSON 对象");
      }
      config = parsed as Record<string, unknown>;
    } catch (error) {
      message.error(error instanceof Error ? error.message : "通知配置 JSON 无效");
      return;
    }
    setSaving(true);
    try {
      await assetReviewApi.saveBillingSlaNotificationRule(projectId, {
        task_type: taskType.trim(),
        trigger_type: triggerType,
        threshold_seconds: Math.floor(thresholdSeconds),
        escalation_level: Math.floor(escalationLevel),
        recipient_strategy: recipientStrategy,
        ...(recipientStrategy === "project_role" ? { recipient_role: recipientRole.trim() } : {}),
        ...(recipientStrategy === "explicit_user" && recipientUserId !== null
          ? { recipient_user_id: Math.floor(recipientUserId) }
          : {}),
        channel_key: channelKey.trim(),
        config,
        enabled: true,
        ...(selectedRuleId ? { rule_id: selectedRuleId } : {}),
      });
      message.success("SLA 通知规则已保存并生成版本记录");
      resetForm();
      await load();
    } catch (error) {
      message.error(error instanceof Error ? error.message : "SLA 通知规则保存失败");
    } finally {
      setSaving(false);
    }
  };

  const toggleRule = async (rule: AssetReviewBillingSlaNotificationRule) => {
    try {
      await assetReviewApi.saveBillingSlaNotificationRule(projectId, {
        task_type: rule.task_type,
        trigger_type: rule.trigger_type,
        threshold_seconds: rule.threshold_seconds,
        escalation_level: rule.escalation_level,
        recipient_strategy: rule.recipient_strategy,
        ...(rule.recipient_role ? { recipient_role: rule.recipient_role } : {}),
        ...(rule.recipient_user_id ? { recipient_user_id: rule.recipient_user_id } : {}),
        channel_key: rule.channel_key,
        config: rule.config,
        enabled: !rule.enabled,
        rule_id: rule.rule_id,
      });
      message.success(rule.enabled ? "通知规则已停用" : "通知规则已启用");
      await load();
    } catch (error) {
      message.error(error instanceof Error ? error.message : "通知规则状态更新失败");
    }
  };

  const evaluate = async () => {
    setEvaluating(true);
    try {
      const result = await assetReviewApi.evaluateBillingSlaNotifications(projectId);
      message.success(`扫描完成：新增 ${result.created} 条待发送通知，未分配接收人 ${result.skipped_unassigned} 条`);
      await load();
    } catch (error) {
      message.error(error instanceof Error ? error.message : "SLA 通知扫描失败");
    } finally {
      setEvaluating(false);
    }
  };

  const replayDeadNotification = async () => {
    if (!replayNotification || !replayRationale.trim()) {
      message.warning("请填写死信恢复理由");
      return;
    }
    setReplaying(true);
    try {
      await assetReviewApi.replayDeadBillingNotification(
        projectId, replayNotification.notification_id, replayRationale.trim(),
      );
      message.success("死信通知已重新加入待发送队列");
      setReplayNotification(null);
      setReplayRationale("");
      await load();
    } catch (error) {
      message.error(error instanceof Error ? error.message : "死信通知恢复失败");
    } finally {
      setReplaying(false);
    }
  };

  const openEvents = async (notificationId: string) => {
    setSelectedNotification(notificationId);
    setEventsOpen(true);
    setEventsLoading(true);
    try {
      const result = await assetReviewApi.listBillingNotificationEvents(projectId, notificationId);
      setEvents(result.items);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "通知执行历史加载失败");
    } finally {
      setEventsLoading(false);
    }
  };

  return (
    <Card
      size="small"
      title="SLA 自动提醒与逾期升级"
      style={{ marginTop: 12 }}
      extra={<Button size="small" onClick={() => void load()} loading={loading}>刷新</Button>}
    >
      <Alert
        type="warning"
        showIcon
        style={{ marginBottom: 12 }}
        message="后台 Worker 默认关闭；只有显式启用 Worker 并注册对应渠道 Provider 后才会自动投递。未注册渠道会保留在待发送队列，通知失败不得影响报告及复核流程。"
      />
      <Typography.Text strong>通知投递运营指标</Typography.Text>
      <Row gutter={[12, 12]} style={{ margin: "8px 0 14px" }}>
        <Col xs={12} sm={8} md={4}>
          <Statistic title="累计通知" value={deliverySummary?.total_notifications ?? 0} />
        </Col>
        <Col xs={12} sm={8} md={4}>
          <Statistic title="已送达" value={deliverySummary?.sent ?? 0} />
        </Col>
        <Col xs={12} sm={8} md={4}>
          <Statistic title="待处理" value={(deliverySummary?.pending ?? 0) + (deliverySummary?.processing ?? 0)} />
        </Col>
        <Col xs={12} sm={8} md={4}>
          <Statistic title="死信" value={deliverySummary?.dead ?? 0} />
        </Col>
        <Col xs={12} sm={8} md={4}>
          <Statistic title="重试中" value={deliverySummary?.failed ?? 0} />
        </Col>
        <Col xs={12} sm={8} md={4}>
          <Statistic title="已取消" value={deliverySummary?.cancelled ?? 0} />
        </Col>
        <Col xs={12} sm={8} md={4}>
          <Statistic
            title="终态送达成功率"
            value={deliverySummary?.delivery_success_rate == null
              ? "—"
              : (deliverySummary.delivery_success_rate * 100).toFixed(1)}
            suffix={deliverySummary?.delivery_success_rate == null ? undefined : "%"}
          />
        </Col>
        <Col xs={12} sm={8} md={4}>
          <Statistic
            title="平均送达耗时"
            value={deliverySummary?.average_delivery_seconds == null
              ? "—"
              : deliverySummary.average_delivery_seconds.toFixed(1)}
            suffix={deliverySummary?.average_delivery_seconds == null ? undefined : "秒"}
          />
        </Col>
      </Row>
      <Row gutter={12}>
        <Col xs={24} lg={12}>
          <Typography.Text strong>按渠道统计</Typography.Text>
          <Table
            rowKey="channel_key"
            size="small"
            pagination={false}
            dataSource={deliverySummary?.by_channel ?? []}
            columns={[
              { title: "渠道", dataIndex: "channel_key", key: "channel_key" },
              { title: "总数", dataIndex: "total_notifications", key: "total_notifications" },
              { title: "送达", dataIndex: "sent", key: "sent" },
              { title: "失败", dataIndex: "failed", key: "failed" },
              { title: "死信", dataIndex: "dead", key: "dead" },
            ]}
            locale={{ emptyText: "暂无渠道投递数据" }}
          />
        </Col>
        <Col xs={24} lg={12}>
          <Typography.Text strong>按任务类型统计</Typography.Text>
          <Table
            rowKey="task_type"
            size="small"
            pagination={false}
            dataSource={deliverySummary?.by_task_type ?? []}
            columns={[
              { title: "任务类型", dataIndex: "task_type", key: "task_type" },
              { title: "总数", dataIndex: "total_notifications", key: "total_notifications" },
              { title: "送达", dataIndex: "sent", key: "sent" },
              { title: "失败", dataIndex: "failed", key: "failed" },
              { title: "死信", dataIndex: "dead", key: "dead" },
            ]}
            locale={{ emptyText: "暂无任务类型投递数据" }}
          />
        </Col>
      </Row>
      <Typography.Text strong>{selectedRuleId ? "编辑通知规则" : "新增通知规则"}</Typography.Text>
      <Space wrap style={{ display: "flex", margin: "8px 0" }}>
        <Input
          value={taskType}
          onChange={(event) => setTaskType(event.target.value)}
          placeholder="任务类型编码"
          maxLength={128}
          style={{ width: 180 }}
        />
        <Select
          value={triggerType}
          onChange={(value) => {
            setTriggerType(value);
            if (value === "before_due" && (thresholdSeconds ?? 0) === 0) setThresholdSeconds(900);
          }}
          style={{ width: 150 }}
          options={[
            { value: "before_due", label: "截止前提醒" },
            { value: "after_due", label: "逾期后升级" },
          ]}
        />
        <InputNumber
          min={triggerType === "before_due" ? 1 : 0}
          precision={0}
          value={thresholdSeconds}
          onChange={setThresholdSeconds}
          addonAfter="秒"
          style={{ width: 150 }}
        />
        <InputNumber
          min={0}
          precision={0}
          value={escalationLevel}
          onChange={setEscalationLevel}
          addonBefore="升级级别"
          style={{ width: 150 }}
        />
        <Select
          value={recipientStrategy}
          onChange={setRecipientStrategy}
          style={{ width: 170 }}
          options={[
            { value: "assignee", label: "当前任务负责人" },
            { value: "project_owner", label: "项目负责人" },
            { value: "project_role", label: "项目角色" },
            { value: "explicit_user", label: "指定项目成员" },
          ]}
        />
        {recipientStrategy === "project_role" && (
          <Input value={recipientRole} onChange={(event) => setRecipientRole(event.target.value)} placeholder="项目角色编码" style={{ width: 160 }} />
        )}
        {recipientStrategy === "explicit_user" && (
          <InputNumber min={1} precision={0} value={recipientUserId} onChange={setRecipientUserId} placeholder="用户 ID" style={{ width: 150 }} />
        )}
        <Input value={channelKey} onChange={(event) => setChannelKey(event.target.value)} placeholder="通知渠道标识" maxLength={128} style={{ width: 190 }} />
        <Button type="primary" onClick={() => void save()} loading={saving}>保存规则</Button>
        {selectedRuleId && <Button onClick={resetForm}>取消编辑</Button>}
      </Space>
      <TextArea
        value={configText}
        onChange={(event) => setConfigText(event.target.value)}
        rows={2}
        placeholder='渠道模板参数 JSON，例如 {"template_key":"billing.sla.reminder"}'
      />
      <Table<AssetReviewBillingSlaNotificationRule>
        rowKey="rule_id"
        size="small"
        style={{ marginTop: 10 }}
        loading={loading}
        pagination={{ pageSize: 5 }}
        dataSource={rules}
        columns={[
          { title: "任务类型", dataIndex: "task_type", key: "task_type" },
          {
            title: "触发",
            dataIndex: "trigger_type",
            key: "trigger_type",
            render: (value: string) => value === "before_due" ? "截止前" : "逾期后",
          },
          { title: "阈值（秒）", dataIndex: "threshold_seconds", key: "threshold_seconds" },
          { title: "升级级别", dataIndex: "escalation_level", key: "escalation_level" },
          { title: "接收人", dataIndex: "recipient_strategy", key: "recipient_strategy" },
          { title: "渠道", dataIndex: "channel_key", key: "channel_key" },
          {
            title: "状态",
            dataIndex: "enabled",
            key: "enabled",
            render: (value: boolean) => (
              <Tag color={value ? "success" : "default"}>{value ? "启用" : "停用"}</Tag>
            ),
          },
          {
            title: "操作", key: "actions",
            render: (_, rule) => (
              <Space>
                <Button size="small" onClick={() => editRule(rule)}>编辑</Button>
                <Button size="small" danger={rule.enabled} onClick={() => void toggleRule(rule)}>
                  {rule.enabled ? "停用" : "启用"}
                </Button>
              </Space>
            ),
          },
        ]}
        locale={{ emptyText: "尚未配置通知规则" }}
      />
      <Space style={{ display: "flex", justifyContent: "space-between", margin: "12px 0 8px" }} wrap>
        <Typography.Text strong>待发送通知队列与执行记录</Typography.Text>
        <Button type="primary" onClick={() => void evaluate()} loading={evaluating}>手动扫描规则并生成通知</Button>
      </Space>
      <Table<AssetReviewBillingNotification>
        rowKey="notification_id"
        size="small"
        loading={loading}
        pagination={{ pageSize: 5 }}
        dataSource={notifications}
        scroll={{ x: 900 }}
        columns={[
          { title: "任务", dataIndex: "task_id", key: "task_id", ellipsis: true },
          { title: "渠道", dataIndex: "channel_key", key: "channel_key" },
          {
            title: "接收人",
            dataIndex: "recipient_user_id",
            key: "recipient_user_id",
            render: (value?: number | null) => value ?? "—",
          },
          {
            title: "状态",
            dataIndex: "status",
            key: "status",
            render: (value: string) => (
              <Tag color={value === "sent" ? "success" : value === "dead" ? "error" : "default"}>
                {value}
              </Tag>
            ),
          },
          { title: "尝试次数", dataIndex: "attempt_count", key: "attempt_count" },
          {
            title: "可重试时间",
            dataIndex: "available_at",
            key: "available_at",
            render: (value: number) => new Date(value * 1000).toLocaleString(),
          },
          { title: "最近错误", dataIndex: "last_error", key: "last_error", ellipsis: true },
          {
            title: "操作",
            key: "actions",
            render: (_, row) => (
              <Space>
                {row.status === "dead" && (
                  <Button size="small" onClick={() => {
                    setReplayNotification(row);
                    setReplayRationale("");
                  }}>
                    人工重放
                  </Button>
                )}
                <Button size="small" onClick={() => void openEvents(row.notification_id)}>
                  查看事件
                </Button>
              </Space>
            ),
          },
        ]}
        locale={{ emptyText: "暂无待发送通知" }}
      />
      <Modal
        title={`人工恢复死信通知 · ${replayNotification?.notification_id ?? ""}`}
        open={replayNotification !== null}
        confirmLoading={replaying}
        okText="确认重新入队"
        cancelText="取消"
        onOk={() => void replayDeadNotification()}
        onCancel={() => {
          setReplayNotification(null);
          setReplayRationale("");
        }}
      >
        <Alert
          type="warning"
          showIcon
          message="重新入队会重置本轮自动重试计数，但不会删除历史尝试事件。请先确认渠道配置和失败原因已处理。"
          style={{ marginBottom: 12 }}
        />
        <Input.TextArea
          value={replayRationale}
          onChange={(event) => setReplayRationale(event.target.value)}
          rows={4}
          maxLength={4000}
          showCount
          placeholder="填写人工恢复原因及已完成的处理措施"
        />
      </Modal>
      <Modal
        title={`通知执行历史 · ${selectedNotification ?? ""}`}
        open={eventsOpen}
        onCancel={() => setEventsOpen(false)}
        footer={<Button onClick={() => setEventsOpen(false)}>关闭</Button>}
        width={720}
      >
        <Table<AssetReviewBillingNotificationEvent>
          rowKey="event_id"
          size="small"
          loading={eventsLoading}
          pagination={false}
          dataSource={events}
          columns={[
            { title: "事件", dataIndex: "event_type", key: "event_type" },
            { title: "尝试次数", dataIndex: "attempt_number", key: "attempt_number" },
            {
              title: "Worker",
              dataIndex: "worker_id",
              key: "worker_id",
              render: (value?: string | null) => value || "—",
            },
            {
              title: "时间",
              dataIndex: "created_at",
              key: "created_at",
              render: (value: number) => new Date(value * 1000).toLocaleString(),
            },
            {
              title: "详情",
              dataIndex: "detail",
              key: "detail",
              render: (value: Record<string, unknown>) => JSON.stringify(value),
            },
          ]}
        />
      </Modal>
    </Card>
  );
}
