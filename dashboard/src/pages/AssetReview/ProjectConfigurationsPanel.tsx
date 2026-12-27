import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Descriptions,
  Empty,
  Modal,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { Link2, RefreshCw } from "lucide-react";
import {
  assetReviewApi,
  type AssetReviewConfigurationRevision,
  type AssetReviewProjectConfigurationBinding,
} from "../../api/modules/assetReview";

type Props = {
  projectId: string;
  canManage: boolean;
};

function formatTime(value: number): string {
  return new Date(value * 1000).toLocaleString();
}

export default function ProjectConfigurationsPanel({
  projectId,
  canManage,
}: Props) {
  const [revisions, setRevisions] = useState<AssetReviewConfigurationRevision[]>([]);
  const [bindings, setBindings] = useState<AssetReviewProjectConfigurationBinding[]>([]);
  const [selectedRevisionId, setSelectedRevisionId] = useState<string>();
  const [loading, setLoading] = useState(false);
  const [loadingMoreRevisions, setLoadingMoreRevisions] = useState(false);
  const [loadingMoreBindings, setLoadingMoreBindings] = useState(false);
  const [revisionOffset, setRevisionOffset] = useState(0);
  const [bindingOffset, setBindingOffset] = useState(0);
  const [hasMoreRevisions, setHasMoreRevisions] = useState(false);
  const [hasMoreBindings, setHasMoreBindings] = useState(false);
  const [saving, setSaving] = useState(false);
  const [detail, setDetail] = useState<AssetReviewProjectConfigurationBinding | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [revisionResult, bindingResult] = await Promise.all([
        assetReviewApi.listProjectAvailableConfigurationRevisions(projectId, { limit: 100, offset: 0 }),
        assetReviewApi.listProjectConfigurationBindings(projectId, { limit: 100, offset: 0 }),
      ]);
      const published = revisionResult.revisions;
      setRevisions(published);
      setBindings(bindingResult.bindings);
      setRevisionOffset(revisionResult.offset);
      setBindingOffset(bindingResult.offset);
      setHasMoreRevisions(revisionResult.has_more);
      setHasMoreBindings(bindingResult.has_more);
      setSelectedRevisionId((current) =>
        current && published.some((revision) => revision.revision_id === current)
          ? current
          : published[0]?.revision_id,
      );
    } catch (error) {
      message.error(error instanceof Error ? error.message : "项目配置加载失败");
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  const loadMoreRevisions = async () => {
    if (loadingMoreRevisions || !hasMoreRevisions) return;
    setLoadingMoreRevisions(true);
    try {
      const nextOffset = revisionOffset + 100;
      const result = await assetReviewApi.listProjectAvailableConfigurationRevisions(
        projectId,
        { limit: 100, offset: nextOffset },
      );
      setRevisions((current) => {
        const known = new Set(current.map((item) => item.revision_id));
        return [...current, ...result.revisions.filter((item) => !known.has(item.revision_id))];
      });
      setRevisionOffset(result.offset);
      setHasMoreRevisions(result.has_more);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "更多可用配置加载失败");
    } finally {
      setLoadingMoreRevisions(false);
    }
  };

  const loadMoreBindings = async () => {
    if (loadingMoreBindings || !hasMoreBindings) return;
    setLoadingMoreBindings(true);
    try {
      const nextOffset = bindingOffset + 100;
      const result = await assetReviewApi.listProjectConfigurationBindings(
        projectId,
        { limit: 100, offset: nextOffset },
      );
      setBindings((current) => {
        const known = new Set(current.map((item) => item.binding_id));
        return [...current, ...result.bindings.filter((item) => !known.has(item.binding_id))];
      });
      setBindingOffset(result.offset);
      setHasMoreBindings(result.has_more);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "更多绑定历史加载失败");
    } finally {
      setLoadingMoreBindings(false);
    }
  };

  const latestBindingByKey = useMemo(() => {
    const latest = new Map<string, string>();
    for (const binding of bindings) {
      const key = `${binding.config_type}::${binding.config_key}`;
      const currentId = latest.get(key);
      const current = bindings.find((item) => item.binding_id === currentId);
      if (
        !current ||
        binding.bound_at > current.bound_at ||
        (binding.bound_at === current.bound_at && binding.binding_id > current.binding_id)
      ) {
        latest.set(key, binding.binding_id);
      }
    }
    return latest;
  }, [bindings]);

  const options = useMemo(
    () => revisions.map((revision) => ({
      value: revision.revision_id,
      label: (
        `${revision.config_type} / ${revision.config_key} · v${revision.version} · `
        + `Schema ${revision.schema_version}`
      ),
    })),
    [revisions],
  );

  const bindSelected = async () => {
    if (!selectedRevisionId) return;
    setSaving(true);
    try {
      const result = await assetReviewApi.bindConfigurationToProject(
        projectId,
        selectedRevisionId,
      );
      setDetail(result.binding);
      await load();
      message.success("项目已绑定指定配置版本；历史绑定快照保持不变");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "项目配置绑定失败");
    } finally {
      setSaving(false);
    }
  };

  const columns: ColumnsType<AssetReviewProjectConfigurationBinding> = [
    { title: "配置类型", dataIndex: "config_type", width: 160 },
    { title: "配置编码", dataIndex: "config_key", width: 180 },
    { title: "Schema 版本", dataIndex: "schema_version", width: 100 },
    {
      title: "配置指纹",
      dataIndex: "configuration_sha256",
      render: (value: string) => (
        <Typography.Text code copyable ellipsis={{ tooltip: value }}>
          {value}
        </Typography.Text>
      ),
    },
    {
      title: "绑定时间",
      dataIndex: "bound_at",
      width: 170,
      render: (value: number) => formatTime(value),
    },
    {
      title: "绑定状态",
      key: "binding_status",
      width: 100,
      render: (_, binding) => {
        const key = `${binding.config_type}::${binding.config_key}`;
        return latestBindingByKey.get(key) === binding.binding_id ? (
          <Tag color="success">当前绑定</Tag>
        ) : (
          <Tag>历史绑定</Tag>
        );
      },
    },
    {
      title: "证据",
      key: "evidence",
      width: 140,
      render: (_, binding) => (
        <Space size={4}>
          <Tag color={binding.validation_run_id ? "success" : "default"}>
            {binding.validation_run_id ? "有校验证据" : "旧版绑定"}
          </Tag>
          {binding.schema_revision_id ? <Tag color="blue">Schema 快照</Tag> : null}
        </Space>
      ),
    },
    {
      title: "详情",
      key: "detail",
      width: 80,
      render: (_, binding) => (
        <Button size="small" type="link" onClick={() => setDetail(binding)}>
          查看
        </Button>
      ),
    },
  ];

  return (
    <Card
      size="small"
      title={
        <Space>
          <Link2 size={16} />
          <span>项目配置版本绑定</span>
        </Space>
      }
      style={{ marginBottom: 16 }}
      extra={
        <Button
          size="small"
          icon={<RefreshCw size={14} />}
          loading={loading}
          onClick={() => void load()}
        >
          刷新
        </Button>
      }
    >
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 12 }}
        message="项目配置采用版本快照"
        description="项目只能绑定本机构已发布且通过校验的配置版本。重新发布配置不会覆盖既有项目绑定；如需切换版本，请新增一条绑定记录。"
      />
      {canManage ? (
        <Space wrap style={{ marginBottom: 12 }}>
          <Select
            showSearch
            optionFilterProp="label"
            placeholder="选择已发布配置版本"
            style={{ minWidth: 420, maxWidth: "100%" }}
            options={options}
            value={selectedRevisionId}
            onChange={setSelectedRevisionId}
            loading={loading}
            notFoundContent="本机构暂无可绑定的已发布配置"
          />
          {hasMoreRevisions ? (
            <Button loading={loadingMoreRevisions} onClick={() => void loadMoreRevisions()}>
              加载更多可用配置
            </Button>
          ) : null}
          <Button
            type="primary"
            icon={<Link2 size={14} />}
            disabled={!selectedRevisionId}
            loading={saving}
            onClick={() =>
              Modal.confirm({
                title: "确认绑定配置版本",
                content: "系统将新增一条不可变绑定记录，并将其作为该配置键的当前绑定；历史项目快照不会被覆盖。",
                okText: "确认绑定",
                cancelText: "取消",
                onOk: bindSelected,
              })
            }
          >
            绑定到项目
          </Button>
        </Space>
      ) : null}
      <Table
        rowKey="binding_id"
        size="small"
        loading={loading}
        columns={columns}
        dataSource={bindings}
        pagination={{ pageSize: 6 }}
        scroll={{ x: 900 }}
        locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="项目尚未绑定配置版本" /> }}
      />
      {hasMoreBindings ? (
        <div style={{ display: "flex", justifyContent: "center", marginTop: 12 }}>
          <Button loading={loadingMoreBindings} onClick={() => void loadMoreBindings()}>
            加载更多绑定历史
          </Button>
        </div>
      ) : null}
      {detail ? (
        <Card
          size="small"
          title="绑定快照详情"
          extra={<Button size="small" type="link" onClick={() => setDetail(null)}>收起</Button>}
          style={{ marginTop: 12 }}
        >
          <Descriptions bordered size="small" column={2}>
            <Descriptions.Item label="配置版本 ID" span={2}>
              <Typography.Text code copyable>{detail.revision_id}</Typography.Text>
            </Descriptions.Item>
            <Descriptions.Item label="校验记录 ID" span={2}>
              {detail.validation_run_id || "旧版本未记录"}
            </Descriptions.Item>
            <Descriptions.Item label="Schema 修订 ID" span={2}>
              {detail.schema_revision_id || "使用专业插件校验"}
            </Descriptions.Item>
          </Descriptions>
          <Typography.Title level={5} style={{ marginTop: 12 }}>配置快照</Typography.Title>
          <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
            {JSON.stringify(detail.configuration_snapshot, null, 2)}
          </pre>
          {detail.schema_snapshot ? (
            <>
              <Typography.Title level={5}>Schema 快照</Typography.Title>
              <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
                {JSON.stringify(detail.schema_snapshot, null, 2)}
              </pre>
            </>
          ) : null}
        </Card>
      ) : null}
    </Card>
  );
}
