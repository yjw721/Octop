import { useCallback, useEffect, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Descriptions,
  Drawer,
  Empty,
  Form,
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
import {
  Archive,
  CheckCircle2,
  Eye,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Send,
  ShieldCheck,
} from "lucide-react";
import {
  assetReviewApi,
  type AssetReviewConfigurationEvent,
  type AssetReviewConfigurationRevision,
  type AssetReviewConfigurationStatus,
  type AssetReviewConfigurationValidationRun,
} from "../../api/modules/assetReview";
import { ApiResponseError } from "../../api/responseError";

type CreateForm = {
  owner_user_id?: number;
  config_type: string;
  config_key: string;
  schema_version: number;
};

const statusLabels: Record<AssetReviewConfigurationStatus, string> = {
  draft: "草稿",
  testing: "测试中",
  pending_approval: "待审批",
  published: "已发布",
  retired: "已退役",
};

const statusColors: Record<AssetReviewConfigurationStatus, string> = {
  draft: "default",
  testing: "processing",
  pending_approval: "warning",
  published: "success",
  retired: "default",
};

function formatTime(value?: number | null): string {
  return value ? new Date(value * 1000).toLocaleString() : "—";
}

function parseConfiguration(raw: string): Record<string, unknown> {
  const value: unknown = JSON.parse(raw);
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error("配置正文必须是 JSON 对象");
  }
  return value as Record<string, unknown>;
}

export default function ConfigurationRegistryPanel() {
  const [revisions, setRevisions] = useState<AssetReviewConfigurationRevision[]>([]);
  const [selected, setSelected] = useState<AssetReviewConfigurationRevision | null>(null);
  const [events, setEvents] = useState<AssetReviewConfigurationEvent[]>([]);
  const [validationRuns, setValidationRuns] = useState<AssetReviewConfigurationValidationRun[]>([]);
  const [validationPassed, setValidationPassed] = useState<Record<string, boolean>>({});
  const [allowed, setAllowed] = useState<boolean | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [revisionOffset, setRevisionOffset] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [saving, setSaving] = useState<string>();
  const [detailOpen, setDetailOpen] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [ownerFilter, setOwnerFilter] = useState<number>();
  const [configurationText, setConfigurationText] = useState("{}");
  const [form] = Form.useForm<CreateForm>();

  const loadRevisions = useCallback(async () => {
    setLoading(true);
    try {
      const result = await assetReviewApi.listConfigurationRevisions({
        ownerUserId: ownerFilter,
        limit: 100,
        offset: 0,
      });
      setRevisions(result.revisions);
      setRevisionOffset(result.offset);
      setHasMore(result.has_more);
      setAllowed(true);
    } catch (error) {
      if (error instanceof ApiResponseError && error.status === 403) {
        setAllowed(false);
      } else {
        message.error(error instanceof Error ? error.message : "配置版本列表加载失败");
      }
    } finally {
      setLoading(false);
    }
  }, [ownerFilter]);

  useEffect(() => {
    void loadRevisions();
  }, [loadRevisions]);

  const loadMoreRevisions = async () => {
    if (loadingMore || !hasMore) return;
    setLoadingMore(true);
    try {
      const result = await assetReviewApi.listConfigurationRevisions({
        ownerUserId: ownerFilter,
        limit: 100,
        offset: revisionOffset + 100,
      });
      setRevisions((current) => {
        const known = new Set(current.map((item) => item.revision_id));
        return [...current, ...result.revisions.filter((item) => !known.has(item.revision_id))];
      });
      setRevisionOffset(result.offset);
      setHasMore(result.has_more);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "更多配置版本加载失败");
    } finally {
      setLoadingMore(false);
    }
  };

  const openDetail = async (revision: AssetReviewConfigurationRevision) => {
    try {
      const result = await assetReviewApi.getConfigurationRevision(revision.revision_id);
      setSelected(result.revision);
      setEvents(result.events);
      setValidationRuns(result.validation_runs);
      setValidationPassed((current) => ({
        ...current,
        [revision.revision_id]: result.validation_runs[0]?.status === "passed",
      }));
      setDetailOpen(true);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "配置详情加载失败");
    }
  };

  const refreshSelected = async (revisionId: string) => {
    const result = await assetReviewApi.getConfigurationRevision(revisionId);
    setSelected(result.revision);
    setEvents(result.events);
    setValidationRuns(result.validation_runs);
    setValidationPassed((current) => ({
      ...current,
      [revisionId]: result.validation_runs[0]?.status === "passed",
    }));
  };

  const createRevision = async (values: CreateForm) => {
    let configuration: Record<string, unknown>;
    try {
      configuration = parseConfiguration(configurationText);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "配置 JSON 格式错误");
      return;
    }
    setSaving("create");
    try {
      const result = await assetReviewApi.createConfigurationRevision({
        ...(values.owner_user_id ? { owner_user_id: values.owner_user_id } : {}),
        config_type: values.config_type.trim(),
        config_key: values.config_key.trim(),
        schema_version: values.schema_version,
        configuration,
      });
      setCreateOpen(false);
      form.resetFields();
      setConfigurationText("{}");
      await loadRevisions();
      await openDetail(result.revision);
      message.success("配置草稿已创建");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "配置创建失败");
    } finally {
      setSaving(undefined);
    }
  };

  const performAction = async (
    revision: AssetReviewConfigurationRevision,
    action: "testing" | "validate" | "submit" | "publish" | "rollback" | "retire",
  ) => {
    setSaving(revision.revision_id);
    try {
      if (action === "testing") {
        await assetReviewApi.startConfigurationTesting(revision.revision_id);
      } else if (action === "validate") {
        const result = await assetReviewApi.validateConfigurationRevision(revision.revision_id);
        setValidationPassed((current) => ({
          ...current,
          [revision.revision_id]: result.validation_run.status === "passed",
        }));
        if (result.validation_run.status === "passed") {
          message.success("配置校验通过");
        } else {
          message.warning(`配置校验未通过：${result.validation_run.diagnostics.length} 项问题`);
        }
      } else if (action === "submit") {
        await assetReviewApi.submitConfigurationForApproval(
          revision.revision_id,
          "配置已完成测试，提交审批",
        );
      } else if (action === "publish") {
        await assetReviewApi.publishConfigurationRevision(
          revision.revision_id,
          "审批通过，正式发布",
        );
      } else if (action === "rollback") {
        const result = await assetReviewApi.rollbackConfigurationRevision(revision.revision_id);
        message.success(`已从历史版本创建新草稿 v${result.revision.version}`);
        await openDetail(result.revision);
      } else {
        await assetReviewApi.retireConfigurationRevision(
          revision.revision_id,
          "管理员执行配置退役",
        );
      }
      await loadRevisions();
      if (action !== "rollback") await refreshSelected(revision.revision_id);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "配置生命周期操作失败");
    } finally {
      setSaving(undefined);
    }
  };

  const confirmAction = (
    revision: AssetReviewConfigurationRevision,
    action: "publish" | "rollback" | "retire",
  ) => {
    const copy = {
      publish: {
        title: "确认发布配置",
        content: "发布后新项目可绑定该版本，同一配置键的旧发布版本将退役；历史项目快照不受影响。",
      },
      rollback: {
        title: "确认回滚配置",
        content: "系统将从该历史版本创建一个新的草稿版本，仍需重新测试、校验和审批。",
      },
      retire: {
        title: "确认退役配置",
        content: "退役后该版本不能再用于新的项目绑定，既有项目绑定快照不受影响。",
      },
    }[action];
    Modal.confirm({
      ...copy,
      okText: "确认",
      cancelText: "取消",
      onOk: () => performAction(revision, action),
    });
  };

  const columns: ColumnsType<AssetReviewConfigurationRevision> = [
      { title: "配置类型", dataIndex: "config_type", width: 180 },
      { title: "配置编码", dataIndex: "config_key", width: 190 },
      { title: "版本", dataIndex: "version", width: 70 },
      { title: "Schema 版本", dataIndex: "schema_version", width: 100 },
      {
        title: "所有者",
        dataIndex: "owner_user_id",
        width: 90,
      },
      {
        title: "状态",
        dataIndex: "status",
        width: 100,
        render: (status: AssetReviewConfigurationStatus) => (
          <Tag color={statusColors[status]}>{statusLabels[status]}</Tag>
        ),
      },
      {
        title: "创建时间",
        dataIndex: "created_at",
        width: 170,
        render: (value: number) => formatTime(value),
      },
      {
        title: "操作",
        key: "actions",
        fixed: "right",
        width: 280,
        render: (_, revision) => (
          <Space size={4} wrap>
            <Button
              size="small"
              icon={<Eye size={13} />}
              onClick={() => void openDetail(revision)}
            >
              详情
            </Button>
            {revision.status === "draft" ? (
              <Button
                size="small"
                icon={<Play size={13} />}
                loading={saving === revision.revision_id}
                onClick={() => void performAction(revision, "testing")}
              >
                开始测试
              </Button>
            ) : null}
            {revision.status === "testing" ? (
              <Button
                size="small"
                icon={<ShieldCheck size={13} />}
                loading={saving === revision.revision_id}
                onClick={() => void performAction(revision, "validate")}
              >
                校验
              </Button>
            ) : null}
            {revision.status === "testing" && validationPassed[revision.revision_id] ? (
              <Button
                size="small"
                icon={<Send size={13} />}
                loading={saving === revision.revision_id}
                onClick={() => void performAction(revision, "submit")}
              >
                送审
              </Button>
            ) : null}
            {revision.status === "pending_approval" ? (
              <Button
                size="small"
                type="primary"
                icon={<CheckCircle2 size={13} />}
                loading={saving === revision.revision_id}
                onClick={() => confirmAction(revision, "publish")}
              >
                发布
              </Button>
            ) : null}
            {revision.status === "published" || revision.status === "retired" ? (
              <Button
                size="small"
                icon={<RotateCcw size={13} />}
                loading={saving === revision.revision_id}
                onClick={() => confirmAction(revision, "rollback")}
              >
                回滚
              </Button>
            ) : null}
            {revision.status === "published" ? (
              <Button
                size="small"
                danger
                icon={<Archive size={13} />}
                loading={saving === revision.revision_id}
                onClick={() => confirmAction(revision, "retire")}
              >
                退役
              </Button>
            ) : null}
          </Space>
        ),
      },
  ];

  if (allowed === false) return null;

  return (
    <Card
      size="small"
      title={
        <Space>
          <ShieldCheck size={16} />
          <span>配置中心</span>
          <Tag color="blue">管理员</Tag>
        </Space>
      }
      style={{ marginBottom: 16 }}
      extra={
        <Space wrap>
          <InputNumber
            min={1}
            precision={0}
            placeholder="机构所有者 ID"
            value={ownerFilter}
            onChange={(value) =>
              setOwnerFilter(typeof value === "number" ? value : undefined)
            }
            style={{ width: 150 }}
          />
          <Button
            size="small"
            icon={<RefreshCw size={14} />}
            loading={loading}
            onClick={() => void loadRevisions()}
          >
            刷新
          </Button>
          <Button
            size="small"
            type="primary"
            icon={<Plus size={14} />}
            onClick={() => setCreateOpen(true)}
          >
            新建配置
          </Button>
        </Space>
      }
    >
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 12 }}
        message="元数据驱动配置管理"
        description={(
          "可创建业务类型、字段标准、模板和规则配置。新增业务结构时，先发布 "
          "config_type=configuration_schema 的 Schema 定义，再创建对应业务配置；"
          "无需为每个新业务类型修改通用程序。"
        )}
      />
      <Table
        rowKey="revision_id"
        size="small"
        loading={loading}
        columns={columns}
        dataSource={revisions}
        pagination={{ pageSize: 8, showSizeChanger: true }}
        scroll={{ x: 1180 }}
        locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无配置版本" /> }}
      />
      {hasMore ? (
        <div style={{ display: "flex", justifyContent: "center", marginTop: 12 }}>
          <Button loading={loadingMore} onClick={() => void loadMoreRevisions()}>
            加载更多配置版本
          </Button>
        </div>
      ) : null}

      <Drawer
        title="配置版本详情"
        open={detailOpen}
        onClose={() => setDetailOpen(false)}
        width={760}
      >
        {selected ? (
          <Space direction="vertical" size={16} style={{ width: "100%" }}>
            <Descriptions bordered size="small" column={2}>
              <Descriptions.Item label="配置类型">{selected.config_type}</Descriptions.Item>
              <Descriptions.Item label="配置编码">{selected.config_key}</Descriptions.Item>
              <Descriptions.Item label="版本">v{selected.version}</Descriptions.Item>
              <Descriptions.Item label="Schema 版本">{selected.schema_version}</Descriptions.Item>
              <Descriptions.Item label="所有者">{selected.owner_user_id}</Descriptions.Item>
              <Descriptions.Item label="状态">
                <Tag color={statusColors[selected.status]}>{statusLabels[selected.status]}</Tag>
              </Descriptions.Item>
              <Descriptions.Item label="配置指纹" span={2}>
                <Typography.Text code copyable>{selected.configuration_sha256}</Typography.Text>
              </Descriptions.Item>
            </Descriptions>
            <div>
              <Typography.Title level={5}>配置正文</Typography.Title>
              <pre
                style={{
                  whiteSpace: "pre-wrap",
                  overflowWrap: "anywhere",
                  background: "var(--ant-color-fill-tertiary)",
                  padding: 12,
                  borderRadius: 8,
                }}
              >
                {JSON.stringify(selected.configuration, null, 2)}
              </pre>
            </div>
            <div>
              <Typography.Title level={5}>校验记录</Typography.Title>
              {validationRuns.length ? validationRuns.map((run) => (
                <Card key={run.validation_id} size="small" style={{ marginBottom: 8 }}>
                  <Space wrap>
                    <Tag color={run.status === "passed" ? "success" : "error"}>
                      {run.status === "passed" ? "通过" : "未通过"}
                    </Tag>
                    <Typography.Text code>{run.validator_version}</Typography.Text>
                    <Typography.Text type="secondary">{formatTime(run.executed_at)}</Typography.Text>
                  </Space>
                  {run.diagnostics.length ? (
                    <pre style={{ whiteSpace: "pre-wrap", marginTop: 8 }}>
                      {JSON.stringify(run.diagnostics, null, 2)}
                    </pre>
                  ) : <Typography.Text type="secondary">无诊断问题</Typography.Text>}
                </Card>
              )) : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="尚无校验记录" />}
            </div>
            <div>
              <Typography.Title level={5}>版本事件</Typography.Title>
              {events.length ? events.map((event) => (
                <div
                  key={event.event_id}
                  style={{
                    borderBottom: "1px solid var(--ant-color-border-secondary)",
                    padding: "8px 0",
                  }}
                >
                  <Space wrap>
                    <Tag>{event.event_type}</Tag>
                    <Typography.Text type="secondary">{formatTime(event.created_at)}</Typography.Text>
                    <Typography.Text type="secondary">操作人 {event.actor_user_id}</Typography.Text>
                  </Space>
                  {event.comment ? <div>{event.comment}</div> : null}
                  {Object.keys(event.payload).length ? (
                    <Typography.Text type="secondary">
                      {JSON.stringify(event.payload)}
                    </Typography.Text>
                  ) : null}
                </div>
              )) : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无版本事件" />}
            </div>
          </Space>
        ) : null}
      </Drawer>

      <Modal
        title="新建配置草稿"
        open={createOpen}
        onCancel={() => setCreateOpen(false)}
        onOk={() => void form.submit()}
        confirmLoading={saving === "create"}
        width={760}
        okText="创建草稿"
        cancelText="取消"
      >
        <Form
          form={form}
          layout="vertical"
          initialValues={{ schema_version: 1 }}
          onFinish={(values) => void createRevision(values)}
        >
          <Space style={{ display: "flex" }} align="start">
            <Form.Item name="owner_user_id" label="机构所有者用户 ID">
              <InputNumber min={1} precision={0} style={{ width: 220 }} placeholder="默认当前管理员" />
            </Form.Item>
            <Form.Item
              name="schema_version"
              label="Schema 版本"
              rules={[{ required: true, message: "请输入 Schema 版本" }]}
            >
              <InputNumber min={1} precision={0} style={{ width: 140 }} />
            </Form.Item>
          </Space>
          <Form.Item
            name="config_type"
            label="配置类型"
            rules={[{ required: true, whitespace: true, message: "请输入配置类型编码" }]}
            extra="例如 configuration_schema、field_dictionary、report_template 或 audit_rule_set。"
          >
            <Input placeholder="配置类型编码" />
          </Form.Item>
          <Form.Item
            name="config_key"
            label="配置编码"
            rules={[{ required: true, whitespace: true, message: "请输入配置编码" }]}
          >
            <Input placeholder="配置对象唯一编码" />
          </Form.Item>
          <Form.Item label="配置正文（JSON）" required>
            <Input.TextArea
              value={configurationText}
              onChange={(event) => setConfigurationText(event.target.value)}
              autoSize={{ minRows: 12, maxRows: 24 }}
              spellCheck={false}
            />
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  );
}
