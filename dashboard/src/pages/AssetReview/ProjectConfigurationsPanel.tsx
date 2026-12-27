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
  type AssetReviewProjectStandardPackageBinding,
  type AssetReviewStandardPackage,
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
  const [standardPackages, setStandardPackages] = useState<AssetReviewStandardPackage[]>([]);
  const [standardPackageOffset, setStandardPackageOffset] = useState(0);
  const [hasMoreStandardPackages, setHasMoreStandardPackages] = useState(false);
  const [loadingMoreStandardPackages, setLoadingMoreStandardPackages] = useState(false);
  const [selectedStandardPackageId, setSelectedStandardPackageId] = useState<string>();
  const [standardBinding, setStandardBinding] =
    useState<AssetReviewProjectStandardPackageBinding | null>(null);
  const [standardBindings, setStandardBindings] =
    useState<AssetReviewProjectStandardPackageBinding[]>([]);
  const [standardBindingOffset, setStandardBindingOffset] = useState(0);
  const [hasMoreStandardBindings, setHasMoreStandardBindings] = useState(false);
  const [loadingMoreStandardBindings, setLoadingMoreStandardBindings] = useState(false);
  const [bindingStandardPackage, setBindingStandardPackage] = useState(false);
  const [standardBindingDetail, setStandardBindingDetail] =
    useState<AssetReviewProjectStandardPackageBinding | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [
        revisionResult,
        bindingResult,
        standardPackageResult,
        currentStandardBindingResult,
        standardBindingResult,
      ] = await Promise.all([
        assetReviewApi.listProjectAvailableConfigurationRevisions(projectId, { limit: 100, offset: 0 }),
        assetReviewApi.listProjectConfigurationBindings(projectId, { limit: 100, offset: 0 }),
        assetReviewApi.listProjectAvailableStandardPackages(projectId, { limit: 100, offset: 0 }),
        assetReviewApi.getCurrentProjectStandardPackageBinding(projectId),
        assetReviewApi.listProjectStandardPackageBindings(projectId, { limit: 100, offset: 0 }),
      ]);
      const published = revisionResult.revisions;
      setRevisions(published);
      setBindings(bindingResult.bindings);
      setRevisionOffset(revisionResult.offset);
      setBindingOffset(bindingResult.offset);
      setHasMoreRevisions(revisionResult.has_more);
      setHasMoreBindings(bindingResult.has_more);
      setStandardPackages(standardPackageResult.items);
      setStandardPackageOffset(standardPackageResult.offset);
      setHasMoreStandardPackages(standardPackageResult.has_more);
      setStandardBinding(currentStandardBindingResult.binding);
      setStandardBindings(standardBindingResult.bindings);
      setStandardBindingOffset(standardBindingResult.offset);
      setHasMoreStandardBindings(standardBindingResult.has_more);
      setSelectedStandardPackageId((current) => {
        if (current && standardPackageResult.items.some((item) => item.package_id === current)) {
          return current;
        }
        const boundPackageId = currentStandardBindingResult.binding?.package_id;
        if (
          boundPackageId &&
          standardPackageResult.items.some((item) => item.package_id === boundPackageId)
        ) {
          return boundPackageId;
        }
        return standardPackageResult.items[0]?.package_id;
      });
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

  const loadMoreStandardPackages = async () => {
    if (loadingMoreStandardPackages || !hasMoreStandardPackages) return;
    setLoadingMoreStandardPackages(true);
    try {
      const result = await assetReviewApi.listProjectAvailableStandardPackages(
        projectId,
        { limit: 100, offset: standardPackageOffset + 100 },
      );
      setStandardPackages((current) => {
        const known = new Set(current.map((item) => item.package_id));
        return [...current, ...result.items.filter((item) => !known.has(item.package_id))];
      });
      setStandardPackageOffset(result.offset);
      setHasMoreStandardPackages(result.has_more);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "更多可绑定标准版本加载失败");
    } finally {
      setLoadingMoreStandardPackages(false);
    }
  };

  const loadMoreStandardBindings = async () => {
    if (loadingMoreStandardBindings || !hasMoreStandardBindings) return;
    setLoadingMoreStandardBindings(true);
    try {
      const result = await assetReviewApi.listProjectStandardPackageBindings(
        projectId,
        { limit: 100, offset: standardBindingOffset + 100 },
      );
      setStandardBindings((current) => {
        const known = new Set(current.map((item) => item.binding_id));
        return [...current, ...result.bindings.filter((item) => !known.has(item.binding_id))];
      });
      setStandardBindingOffset(result.offset);
      setHasMoreStandardBindings(result.has_more);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "更多标准版本绑定历史加载失败");
    } finally {
      setLoadingMoreStandardBindings(false);
    }
  };

  const bindSelectedStandardPackage = async () => {
    if (!selectedStandardPackageId) return;
    setBindingStandardPackage(true);
    try {
      const result = await assetReviewApi.bindStandardPackageToProject(
        projectId,
        selectedStandardPackageId,
      );
      setStandardBinding(result.binding);
      setStandardBindingDetail(result.binding);
      await load();
      message.success(
        `项目已固定绑定标准版本 V${result.binding.package_version_number}；历史绑定快照保留。`,
      );
    } catch (error) {
      message.error(error instanceof Error ? error.message : "项目标准版本绑定失败");
    } finally {
      setBindingStandardPackage(false);
    }
  };

  const rollbackStandardPackage = async (binding: AssetReviewProjectStandardPackageBinding) => {
    setBindingStandardPackage(true);
    try {
      const result = await assetReviewApi.rollbackProjectStandardPackageBinding(
        projectId,
        binding.binding_id,
      );
      setStandardBinding(result.binding);
      setStandardBindingDetail(result.binding);
      await load();
      message.success(`已将项目标准版本回滚至 V${result.binding.package_version_number}。`);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "项目标准版本回滚失败");
    } finally {
      setBindingStandardPackage(false);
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
      <Card
        size="small"
        title="项目资产评估标准包版本绑定"
        style={{ marginBottom: 16 }}
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="项目固定使用明确的机构标准版本"
          description="新绑定固定项目标准版本；机构升级不会自动改变项目。回滚会追加历史版本快照。未通过技术验证的规则不得执行。"
        />
        {standardBinding ? (
          <Descriptions bordered size="small" column={2} style={{ marginBottom: 12 }}>
            <Descriptions.Item label="当前标准版本">
              <Tag color="success">V{standardBinding.package_version_number}</Tag>
              {standardBinding.package_name}
            </Descriptions.Item>
            <Descriptions.Item label="标准包状态">
              {standardBinding.package_status === "active" ? (
                <Tag color="success">已启用</Tag>
              ) : (
                <Tag>历史版本</Tag>
              )}
            </Descriptions.Item>
            <Descriptions.Item label="绑定序号">
              {standardBinding.binding_sequence}
            </Descriptions.Item>
            <Descriptions.Item label="绑定时间">
              {formatTime(standardBinding.bound_at)}
            </Descriptions.Item>
            <Descriptions.Item label="源文件 SHA-256" span={2}>
              <Typography.Text code copyable>{standardBinding.source_sha256}</Typography.Text>
            </Descriptions.Item>
            <Descriptions.Item label="解析配置 SHA-256" span={2}>
              <Typography.Text code copyable>
                {standardBinding.profile_sha256 || "未记录"}
              </Typography.Text>
            </Descriptions.Item>
          </Descriptions>
        ) : (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description="项目尚未绑定机构资产评估标准包"
          />
        )}
        {canManage ? (
          <Space wrap style={{ marginBottom: 12 }}>
            <Select
              showSearch
              optionFilterProp="label"
              placeholder="选择本机构已启用标准版本"
              style={{ minWidth: 380, maxWidth: "100%" }}
              value={selectedStandardPackageId}
              onChange={setSelectedStandardPackageId}
              options={standardPackages.map((item) => ({
                value: item.package_id,
                label: `V${item.version_number} · ${item.name} · ${item.item_count} 条`,
              }))}
              loading={loading}
              notFoundContent="本机构暂无已启用标准版本"
            />
            {hasMoreStandardPackages ? (
              <Button
                loading={loadingMoreStandardPackages}
                onClick={() => void loadMoreStandardPackages()}
              >
                加载更多标准版本
              </Button>
            ) : null}
            <Button
              type="primary"
              icon={<Link2 size={14} />}
              disabled={!selectedStandardPackageId}
              loading={bindingStandardPackage}
              onClick={() =>
                Modal.confirm({
                  title: "确认固定项目标准版本",
                  content: "系统将创建不可变项目绑定快照。后续机构标准包升级不会自动改变本项目使用的版本。",
                  okText: "确认绑定",
                  cancelText: "取消",
                  onOk: bindSelectedStandardPackage,
                })
              }
            >
              绑定标准版本
            </Button>
          </Space>
        ) : null}
        <Table
          rowKey="binding_id"
          size="small"
          dataSource={standardBindings}
          loading={loading}
          pagination={{ pageSize: 5 }}
          scroll={{ x: 900 }}
          columns={[
            {
              title: "版本",
              dataIndex: "package_version_number",
              width: 80,
              render: (value: number) => `V${value}`,
            },
            { title: "标准包", dataIndex: "package_name" },
            {
              title: "绑定动作",
              dataIndex: "binding_action",
              width: 90,
              render: (value: string) => value === "rollback" ? "回滚" : "绑定",
            },
            {
              title: "绑定时间",
              dataIndex: "bound_at",
              width: 170,
              render: (value: number) => formatTime(value),
            },
            {
              title: "绑定序号",
              dataIndex: "binding_sequence",
              width: 90,
            },
            {
              title: "状态",
              key: "current",
              width: 100,
              render: (_, item) =>
                standardBinding?.binding_id === item.binding_id ? (
                  <Tag color="success">当前绑定</Tag>
                ) : (
                  <Tag>历史绑定</Tag>
                ),
            },
            {
              title: "操作",
              key: "actions",
              width: 150,
              render: (_, item) => (
                <Space size={4}>
                  <Button
                    size="small"
                    type="link"
                    onClick={() => setStandardBindingDetail(item)}
                  >
                    快照
                  </Button>
                  {canManage && standardBinding?.binding_id !== item.binding_id ? (
                    <Button
                      size="small"
                      type="link"
                      loading={bindingStandardPackage}
                      onClick={() =>
                        Modal.confirm({
                          title: `回滚到标准版本 V${item.package_version_number}？`,
                          content: "将新增一条回滚绑定记录，不会删除或修改当前及历史快照。",
                          okText: "确认回滚",
                          cancelText: "取消",
                          onOk: () => rollbackStandardPackage(item),
                        })
                      }
                    >
                      回滚
                    </Button>
                  ) : null}
                </Space>
              ),
            },
          ]}
          locale={{
            emptyText: (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description="暂无标准版本绑定历史"
              />
            ),
          }}
        />
        {hasMoreStandardBindings ? (
          <div style={{ display: "flex", justifyContent: "center", marginTop: 12 }}>
            <Button
              loading={loadingMoreStandardBindings}
              onClick={() => void loadMoreStandardBindings()}
            >
              加载更多标准绑定历史
            </Button>
          </div>
        ) : null}
        {standardBindingDetail ? (
          <Card
            size="small"
            title="项目标准包绑定快照"
            extra={
              <Button size="small" type="link" onClick={() => setStandardBindingDetail(null)}>
                收起
              </Button>
            }
            style={{ marginTop: 12 }}
          >
            <Descriptions bordered size="small" column={2}>
              <Descriptions.Item label="绑定 ID" span={2}>
                <Typography.Text code copyable>{standardBindingDetail.binding_id}</Typography.Text>
              </Descriptions.Item>
              <Descriptions.Item label="快照 SHA-256" span={2}>
                <Typography.Text code copyable>
                  {standardBindingDetail.snapshot_sha256}
                </Typography.Text>
              </Descriptions.Item>
              <Descriptions.Item label="绑定动作">
                {standardBindingDetail.binding_action}
              </Descriptions.Item>
              <Descriptions.Item label="回滚目标">
                {standardBindingDetail.rollback_target_binding_id || "—"}
              </Descriptions.Item>
            </Descriptions>
            <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
              {JSON.stringify(standardBindingDetail.package_snapshot, null, 2)}
            </pre>
          </Card>
        ) : null}
      </Card>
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
