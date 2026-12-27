import { useCallback, useEffect, useRef, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Drawer,
  Empty,
  Input,
  Modal,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { Check, Download, FileSpreadsheet, RefreshCw, UploadCloud, X } from "lucide-react";
import {
  assetReviewApi,
  type AssetReviewStandardItem,
  type AssetReviewStandardItemEvent,
  type AssetReviewStandardPackage,
  type AssetReviewStandardPackageEvent,
} from "../../api/modules/assetReview";

function formatPayload(payload: Record<string, unknown>): string {
  return Object.entries(payload)
    .map(([key, value]) => `${key}: ${String(value ?? "")}`)
    .join(" · ");
}

export default function StandardPackagesPanel() {
  const fileInput = useRef<HTMLInputElement>(null);
  const [packages, setPackages] = useState<AssetReviewStandardPackage[]>([]);
  const [packageHasMore, setPackageHasMore] = useState(false);
  const [loadingMorePackages, setLoadingMorePackages] = useState(false);
  const [selected, setSelected] = useState<AssetReviewStandardPackage | null>(null);
  const [items, setItems] = useState<AssetReviewStandardItem[]>([]);
  const [itemHasMore, setItemHasMore] = useState(false);
  const [selectedItemTotal, setSelectedItemTotal] = useState(0);
  const [selectedSheetRole, setSelectedSheetRole] = useState<string>();
  const [loadingMoreItems, setLoadingMoreItems] = useState(false);
  const [events, setEvents] = useState<AssetReviewStandardPackageEvent[]>([]);
  const [itemEvents, setItemEvents] = useState<Record<string, AssetReviewStandardItemEvent[]>>({});
  const [selectedItemIds, setSelectedItemIds] = useState<string[]>([]);
  const [bulkReviewing, setBulkReviewing] = useState(false);
  const [rejectTarget, setRejectTarget] = useState<
    | { kind: "single"; item: AssetReviewStandardItem }
    | { kind: "batch"; itemIds: string[] }
    | null
  >(null);
  const [rejectComment, setRejectComment] = useState("");
  const [rejecting, setRejecting] = useState(false);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [pendingFile, setPendingFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<
    Awaited<ReturnType<typeof assetReviewApi.previewStandardWorkbook>> | null
  >(null);
  const [compareTargetId, setCompareTargetId] = useState<string>();
  const [comparison, setComparison] = useState<
    Awaited<ReturnType<typeof assetReviewApi.compareStandardPackages>> | null
  >(null);
  const [compareOpen, setCompareOpen] = useState(false);
  const [comparing, setComparing] = useState(false);
  const [activating, setActivating] = useState(false);

  const loadPackages = useCallback(async () => {
    setLoading(true);
    try {
      const result = await assetReviewApi.listStandardPackages(100, 0);
      setPackages(result.items);
      setPackageHasMore(result.has_more);
      setSelected((current) => {
        if (!current) return null;
        return result.items.find((item) => item.package_id === current.package_id) ?? current;
      });
    } catch (error) {
      message.error(error instanceof Error ? error.message : "机构标准批次加载失败");
    } finally {
      setLoading(false);
    }
  }, []);

  const loadPackage = useCallback(async (packageId: string, sheetRole?: string) => {
    try {
      const [result, history] = await Promise.all([
        assetReviewApi.getStandardPackage(packageId, 100, 0, sheetRole),
        assetReviewApi.listStandardPackageEvents(packageId),
      ]);
      setSelected(result.package);
      setItems(result.items);
      setSelectedItemIds([]);
      setSelectedSheetRole(sheetRole);
      setSelectedItemTotal(result.total);
      setItemHasMore(result.has_more);
      setEvents(history.items);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "机构标准详情加载失败");
    }
  }, []);

  const loadMorePackages = async () => {
    if (loadingMorePackages || !packageHasMore) return;
    setLoadingMorePackages(true);
    try {
      const result = await assetReviewApi.listStandardPackages(100, packages.length);
      setPackages((current) => {
        const known = new Set(current.map((item) => item.package_id));
        return [...current, ...result.items.filter((item) => !known.has(item.package_id))];
      });
      setPackageHasMore(result.has_more);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "更多标准批次加载失败");
    } finally {
      setLoadingMorePackages(false);
    }
  };

  const loadMoreItems = async () => {
    if (!selected || loadingMoreItems || !itemHasMore) return;
    setLoadingMoreItems(true);
    try {
      const result = await assetReviewApi.getStandardPackage(
        selected.package_id,
        100,
        items.length,
        selectedSheetRole,
      );
      setItems((current) => {
        const known = new Set(current.map((item) => item.item_id));
        return [...current, ...result.items.filter((item) => !known.has(item.item_id))];
      });
      setSelectedItemTotal(result.total);
      setItemHasMore(result.has_more);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "更多标准数据行加载失败");
    } finally {
      setLoadingMoreItems(false);
    }
  };

  useEffect(() => {
    if (open) void loadPackages();
  }, [open, loadPackages]);

  const importWorkbook = async (file?: File) => {
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".xlsx")) {
      message.error("请选择 .xlsx 格式的机构填报工作簿");
      return;
    }
    setUploading(true);
    try {
      const result = await assetReviewApi.previewStandardWorkbook(file);
      setPendingFile(file);
      setPreview(result);
      setPreviewOpen(true);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "机构标准工作簿预检失败");
    } finally {
      setUploading(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  };

  const confirmImport = async () => {
    if (!pendingFile) return;
    setUploading(true);
    try {
      const result = await assetReviewApi.importStandardWorkbook(
        pendingFile,
        preview?.profile_sha256,
      );
      await loadPackages();
      await loadPackage(result.package.package_id);
      setOpen(true);
      setPreviewOpen(false);
      setPendingFile(null);
      setPreview(null);
      message.success(
        result.duplicate
          ? "检测到相同文件和解析配置，已返回原批次，未重复创建数据。"
          : `导入完成：${result.package.item_count} 条数据已保存为待审核草稿，未自动启用。`,
      );
    } catch (error) {
      message.error(error instanceof Error ? error.message : "机构标准导入失败");
    } finally {
      setUploading(false);
    }
  };

  const loadItemEvents = async (itemId: string) => {
    try {
      const result = await assetReviewApi.listStandardItemEvents(itemId);
      setItemEvents((current) => ({ ...current, [itemId]: result.items }));
    } catch (error) {
      message.error(error instanceof Error ? error.message : "审核事件加载失败");
    }
  };

  const downloadSource = async () => {
    if (!selected) return;
    try {
      const blob = await assetReviewApi.downloadStandardWorkbook(selected.package_id);
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = selected.source_filename;
      link.click();
      window.setTimeout(() => window.URL.revokeObjectURL(url), 1000);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "原始工作簿下载失败");
    }
  };

  const reviewItem = async (
    item: AssetReviewStandardItem,
    decision: "confirmed" | "rejected",
  ) => {
    if (decision === "rejected") {
      setRejectTarget({ kind: "single", item });
      setRejectComment("");
      return;
    }
    try {
      await assetReviewApi.reviewStandardItem(
        item.item_id,
        "confirmed",
        "机构专业人员确认",
      );
      setItemEvents((current) => {
        const next = { ...current };
        delete next[item.item_id];
        return next;
      });
      if (selected) await loadPackage(selected.package_id);
      await loadItemEvents(item.item_id);
      await loadPackages();
      message.success("数据项已确认");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "数据项审核失败");
    }
  };

  const reviewSelectedItems = async (decision: "confirmed" | "rejected") => {
    if (!selected || selectedItemIds.length === 0) return;
    if (decision === "rejected") {
      setRejectTarget({ kind: "batch", itemIds: [...selectedItemIds] });
      setRejectComment("");
      return;
    }
    setBulkReviewing(true);
    try {
      const result = await assetReviewApi.reviewStandardItems(
        selected.package_id,
        selectedItemIds,
        "confirmed",
        "批量专业确认",
      );
      setSelectedItemIds([]);
      setItemEvents({});
      await loadPackage(selected.package_id);
      await loadPackages();
      message.success(`已确认 ${result.reviewed_count} 条数据`);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "批量审核失败");
    } finally {
      setBulkReviewing(false);
    }
  };

  const submitRejection = async () => {
    if (!rejectTarget || !rejectComment.trim() || !selected) return;
    setRejecting(true);
    try {
      if (rejectTarget.kind === "single") {
        const item = rejectTarget.item;
        await assetReviewApi.reviewStandardItem(item.item_id, "rejected", rejectComment.trim());
        setItemEvents((current) => {
          const next = { ...current };
          delete next[item.item_id];
          return next;
        });
        await loadPackage(selected.package_id);
        await loadItemEvents(item.item_id);
      } else {
        const result = await assetReviewApi.reviewStandardItems(
          selected.package_id,
          rejectTarget.itemIds,
          "rejected",
          rejectComment.trim(),
        );
        setSelectedItemIds([]);
        setItemEvents({});
        await loadPackage(selected.package_id);
        message.success(`已退回 ${result.reviewed_count} 条数据`);
      }
      await loadPackages();
      setRejectTarget(null);
      setRejectComment("");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "退回数据项失败");
    } finally {
      setRejecting(false);
    }
  };

  const compareVersions = async () => {
    if (!selected || !compareTargetId) return;
    setComparing(true);
    try {
      const result = await assetReviewApi.compareStandardPackages(
        selected.package_id,
        compareTargetId,
      );
      setComparison(result);
      setCompareOpen(true);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "标准版本比较失败");
    } finally {
      setComparing(false);
    }
  };

  const activatePackage = async () => {
    if (!selected) return;
    setActivating(true);
    try {
      await assetReviewApi.activateStandardPackage(selected.package_id);
      await loadPackages();
      await loadPackage(selected.package_id);
      message.success("标准版本已启用；CEL/计算规则仍须技术验证通过后才能执行");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "标准版本启用失败");
    } finally {
      setActivating(false);
    }
  };

  const diagnostics = Array.isArray(selected?.summary.warnings)
    ? (selected.summary.warnings as Array<Record<string, unknown>>)
    : [];
  const roleCoverage =
    selected?.summary.role_coverage &&
    typeof selected.summary.role_coverage === "object"
      ? (selected.summary.role_coverage as Record<
          string,
          { present?: boolean; sheet_count?: number; item_count?: number }
        >)
      : {};
  const blockingDiagnostics = diagnostics.filter((item) => item.blocking === true);
  const blockingDiagnosticCount = Number(
    selected?.summary.blocking_error_count ?? blockingDiagnostics.length,
  );

  const columns: ColumnsType<AssetReviewStandardItem> = [
    { title: "工作表", dataIndex: "sheet_name", width: 150, fixed: "left" },
    { title: "源行", dataIndex: "row_number", width: 70 },
    { title: "记录标识", dataIndex: "item_key", width: 150 },
    {
      title: "原表状态",
      dataIndex: "source_status",
      width: 120,
      render: (value: string) => value || "未填写",
    },
    {
      title: "技术状态",
      dataIndex: "technical_state",
      width: 115,
      render: (value: AssetReviewStandardItem["technical_state"]) =>
        value === "pending" ? (
          <Tag color="warning">待技术验证</Tag>
        ) : value === "passed" ? (
          <Tag color="success">技术通过</Tag>
        ) : value === "failed" ? (
          <Tag color="error">技术未通过</Tag>
        ) : (
          <Tag>不适用</Tag>
        ),
    },
    {
      title: "系统复核",
      dataIndex: "review_state",
      width: 100,
      render: (value: AssetReviewStandardItem["review_state"]) => (
        <Tag color={value === "confirmed" ? "success" : value === "rejected" ? "error" : "default"}>
          {value === "confirmed" ? "已确认" : value === "rejected" ? "已退回" : "待确认"}
        </Tag>
      ),
    },
    {
      title: "字段内容",
      dataIndex: "payload",
      render: (value: Record<string, unknown>) => (
        <Typography.Text ellipsis={{ tooltip: formatPayload(value) }}>
          {formatPayload(value)}
        </Typography.Text>
      ),
    },
    {
      title: "操作",
      key: "actions",
      width: 150,
      fixed: "right",
      render: (_, item) =>
        selected?.status === "draft" && item.review_state === "pending" ? (
          <Space size={4}>
            <Button
              size="small"
              type="primary"
              icon={<Check size={13} />}
              onClick={() => void reviewItem(item, "confirmed")}
            >
              确认
            </Button>
            <Button
              size="small"
              danger
              icon={<X size={13} />}
              onClick={() => void reviewItem(item, "rejected")}
            >
              退回
            </Button>
          </Space>
        ) : null,
    },
  ];

  return (
    <>
      <Modal
        title="退回机构补充或修订"
        open={rejectTarget !== null}
        okText="确认退回"
        cancelText="取消"
        confirmLoading={rejecting}
        okButtonProps={{ disabled: !rejectComment.trim() }}
        onCancel={() => {
          setRejectTarget(null);
          setRejectComment("");
        }}
        onOk={() => void submitRejection()}
      >
        <Typography.Paragraph>
          {rejectTarget?.kind === "batch"
            ? `将退回所选 ${rejectTarget.itemIds.length} 条记录。`
            : "请说明该数据项需要补充或修订的原因。"}
        </Typography.Paragraph>
        <Input.TextArea
          rows={4}
          maxLength={4000}
          showCount
          value={rejectComment}
          onChange={(event) => setRejectComment(event.target.value)}
          placeholder="填写具体退回原因、缺失材料或需要修订的内容"
        />
      </Modal>
      <Modal
        title="机构标准版本差异比较"
        open={compareOpen}
        width={980}
        footer={null}
        onCancel={() => setCompareOpen(false)}
      >
        {comparison ? (
          <Space direction="vertical" size={12} style={{ width: "100%" }}>
            <Space wrap>
              <Tag>基准批次 {comparison.base_package_id}</Tag>
              <Tag>目标批次 {comparison.target_package_id}</Tag>
              <Tag color="success">新增 {comparison.added_count}</Tag>
              <Tag color="error">删除 {comparison.removed_count}</Tag>
              <Tag color="warning">变更 {comparison.changed_count}</Tag>
              <Tag>未变更 {comparison.unchanged_count}</Tag>
            </Space>
            {comparison.truncated ? (
              <Alert type="warning" message="差异样例超过展示上限，仅展示每类前 200 条。" />
            ) : null}
            <Typography.Text strong>新增记录</Typography.Text>
            <Table
              size="small"
              rowKey={(item) => `${String(item.sheet_role ?? "")}:${String(item.item_key)}`}
              pagination={false}
              dataSource={comparison.added}
              columns={[
                { title: "主题", dataIndex: "sheet_role" },
                { title: "记录标识", dataIndex: "item_key" },
                {
                  title: "内容",
                  dataIndex: "payload",
                  render: (value: unknown) =>
                    String(JSON.stringify(value ?? {})),
                },
              ]}
            />
            <Typography.Text strong>删除记录</Typography.Text>
            <Table
              size="small"
              rowKey={(item) => `${String(item.sheet_role ?? "")}:${String(item.item_key)}`}
              pagination={false}
              dataSource={comparison.removed}
              columns={[
                { title: "主题", dataIndex: "sheet_role" },
                { title: "记录标识", dataIndex: "item_key" },
                {
                  title: "原内容",
                  dataIndex: "payload",
                  render: (value: unknown) => String(JSON.stringify(value ?? {})),
                },
              ]}
            />
            <Typography.Text strong>变更记录</Typography.Text>
            <Table
              size="small"
              rowKey={(item) => String(item.before.item_key)}
              pagination={false}
              dataSource={comparison.changed}
              columns={[
                {
                  title: "主题",
                  render: (_, item) => String(item.after.sheet_role ?? ""),
                },
                {
                  title: "记录标识",
                  render: (_, item) => String(item.after.item_key ?? ""),
                },
                {
                  title: "变更前",
                  render: (_, item) => String(JSON.stringify(item.before.payload ?? {})),
                },
                {
                  title: "变更后",
                  render: (_, item) => String(JSON.stringify(item.after.payload ?? {})),
                },
              ]}
            />
          </Space>
        ) : null}
      </Modal>
      <Modal
        title="机构数据标准导入预览"
        open={previewOpen}
        width={920}
        okText="确认导入为待审核批次"
        cancelText="取消"
        confirmLoading={uploading}
        onCancel={() => {
          setPreviewOpen(false);
          setPendingFile(null);
          setPreview(null);
        }}
        onOk={() => void confirmImport()}
      >
        {preview ? (
          <Space direction="vertical" size={12} style={{ width: "100%" }}>
            <Typography.Text strong>{preview.filename}</Typography.Text>
            <Space wrap>
              <Tag>识别数据行 {preview.item_count}</Tag>
              <Tag color="warning">
                技术待验证规则 {Number(preview.summary.technical_rule_pending_count ?? 0)}
              </Tag>
              <Tag>跨表引用关系 {Number(preview.summary.reference_edge_count ?? 0)}</Tag>
              <Tag>工作表 {Object.keys(
                (preview.summary.sheet_roles ?? {}) as Record<string, string>,
              ).length}</Tag>
              <Tag color="warning">
                诊断 {Number(
                  preview.summary.warning_count ??
                    (Array.isArray(preview.summary.warnings)
                      ? preview.summary.warnings.length
                      : 0),
                )}
                {preview.summary.diagnostics_truncated === true ? "（已截断）" : ""}
              </Tag>
              <Tag
                color={
                  Number(preview.summary.blocking_error_count ?? 0) > 0
                    ? "error"
                    : "success"
                }
              >
                阻断错误 {Number(preview.summary.blocking_error_count ?? 0)}
              </Tag>
            </Space>
            {Number(preview.summary.blocking_error_count ?? 0) > 0 ? (
              <Alert
                type="error"
                showIcon
                message="本次导入存在阻断性错误"
                description="仍可保存为待审核草稿以便查看和修正，但该批次不能启用。修正源工作簿后请重新导入。"
              />
            ) : null}
            <Card size="small" title="19 个主题覆盖">
              <Space wrap>
                {Object.entries(
                  (preview.summary.role_coverage ?? {}) as Record<
                    string,
                    { present?: boolean; item_count?: number }
                  >,
                ).map(([role, coverage]) => (
                  <Tag key={role} color={coverage.present ? "success" : "default"}>
                    {role} · {coverage.present ? `${coverage.item_count ?? 0} 行` : "缺失"}
                  </Tag>
                ))}
              </Space>
            </Card>
            <Table
              size="small"
              rowKey={(item) => `${item.sheet_role ?? ""}:${item.item_key}`}
              pagination={false}
              dataSource={preview.preview_items.slice(0, 20)}
              columns={[
                { title: "工作表", dataIndex: "sheet_name" },
                { title: "源行", dataIndex: "row_number", width: 70 },
                { title: "记录标识", dataIndex: "item_key" },
                {
                  title: "内容预览",
                  dataIndex: "payload",
                  render: (value: Record<string, unknown>) => (
                    <Typography.Text ellipsis={{ tooltip: formatPayload(value) }}>
                      {formatPayload(value)}
                    </Typography.Text>
                  ),
                },
              ]}
            />
            {preview.summary.diagnostics_truncated === true ? (
              <Alert
                type="error"
                showIcon
                message="诊断数量超过展示上限"
                description="系统保留了完整错误数量统计，但只返回前 4,999 条诊断明细及一条截断提示；该批次不能启用。"
              />
            ) : null}
            {Array.isArray(preview.summary.warnings) &&
            preview.summary.warnings.length > 0 ? (
              <Alert
                type="warning"
                showIcon
                message="导入诊断摘要"
                description={
                  <Space direction="vertical" size={2}>
                    {(preview.summary.warnings as Array<Record<string, unknown>>)
                      .slice(0, 10)
                      .map((item, index) => (
                        <Typography.Text key={index}>
                          {String(item.sheet_name ?? "")} 第 {String(item.row_number ?? "")} 行 ·
                          {String(item.code ?? "")} · {String(item.message ?? "")}
                        </Typography.Text>
                      ))}
                  </Space>
                }
              />
            ) : null}
          </Space>
        ) : null}
      </Modal>
      <Card
        size="small"
        title={
          <Space>
            <FileSpreadsheet size={16} />
            <span>机构数据标准与专业规则</span>
          </Space>
        }
        extra={
          <Space>
            <input
              ref={fileInput}
              type="file"
              accept=".xlsx"
              style={{ display: "none" }}
              onChange={(event) => void importWorkbook(event.target.files?.[0])}
            />
            <Button
              size="small"
              icon={<UploadCloud size={14} />}
              loading={uploading}
              onClick={() => fileInput.current?.click()}
            >
              导入机构 Excel
            </Button>
            <Button size="small" icon={<RefreshCw size={14} />} onClick={() => setOpen(true)}>
              批次管理
            </Button>
          </Space>
        }
      >
        <Typography.Text type="secondary">
          导入字段字典、字段映射、审核规则、报告章节映射、流程权限及准则规则。导入记录默认待确认，不会直接成为生产规则。
        </Typography.Text>
        {packages.length > 0 ? (
          <div style={{ marginTop: 10 }}>
            <Space wrap>
              {packages.slice(0, 3).map((item) => (
                <Tag key={item.package_id} color={item.status === "active" ? "success" : "default"}>
                  {item.name} · {item.confirmed_count}/{item.item_count} 已确认
                </Tag>
              ))}
            </Space>
          </div>
        ) : null}
      </Card>

      <Drawer
        title="机构数据标准批次管理"
        open={open}
        onClose={() => setOpen(false)}
        width={1080}
        extra={
          <Button
            type="primary"
            disabled={
              !selected ||
              selected.status !== "draft" ||
              selected.confirmed_dictionary_count < 1 ||
              selected.pending_count > 0 ||
              selected.rejected_count > 0 ||
              Number(selected.summary.blocking_error_count ?? 0) > 0
            }
            loading={activating}
            onClick={() => void activatePackage()}
          >
            启用已确认配置
          </Button>
        }
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="安全规则"
          description="工作簿中的示例行不会导入；原表中的确认状态只作为来源信息保存。所有导入记录均需在系统内再次审核，只有全部记录均已确认、且不存在阻断性导入错误时，批次才允许启用。相同文件和解析配置重复导入将返回原批次。"
        />
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "minmax(260px, 320px) minmax(0, 1fr)",
            gap: 16,
          }}
        >
          <Card title="导入批次" size="small" loading={loading}>
            {packages.length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无导入批次" />
            ) : (
              <Space direction="vertical" style={{ width: "100%" }} size={6}>
                {packages.map((item) => (
                  <Button
                    key={item.package_id}
                    block
                    type={selected?.package_id === item.package_id ? "primary" : "default"}
                    style={{ height: "auto", textAlign: "left", padding: 10 }}
                    onClick={() => void loadPackage(item.package_id)}
                  >
                    <div>
                      <div>{item.name}</div>
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        V{item.version_number} · {item.status === "active"
                          ? "已启用"
                          : item.status === "archived"
                            ? "已归档"
                            : "草稿"} · {item.confirmed_count}/{item.item_count} 已确认
                      </Typography.Text>
                    </div>
                  </Button>
                ))}
              </Space>
            )}
            {packageHasMore ? (
              <Button
                block
                style={{ marginTop: 8 }}
                loading={loadingMorePackages}
                onClick={() => void loadMorePackages()}
              >
                加载更多批次（已加载 {packages.length}）
              </Button>
            ) : null}
          </Card>
          <Card
            size="small"
            title={selected ? `V${selected.version_number} · ${selected.name}` : "请选择导入批次"}
            extra={
              selected ? (
                <Tag>
                  {selected.status === "active"
                    ? "已启用"
                    : selected.status === "archived"
                      ? "已归档"
                      : "草稿"}
                </Tag>
              ) : null
            }
          >
            {!selected ? (
              <Empty description="选择左侧批次查看导入内容" />
            ) : (
              <>
                {Object.keys(roleCoverage).length > 0 ? (
                  <Card size="small" title="V2.2 主题覆盖情况" style={{ marginBottom: 12 }}>
                    <Space wrap>
                      {Object.entries(roleCoverage).map(([role, coverage]) => (
                        <Tag key={role} color={coverage.present ? "success" : "default"}>
                          {role} · {coverage.present ? "已提供" : "缺失"} · {coverage.item_count ?? 0} 行
                        </Tag>
                      ))}
                    </Space>
                  </Card>
                ) : null}
                {selected.technical_pending_count > 0 ||
                selected.technical_failed_count > 0 ? (
                  <Alert
                    type={selected.technical_failed_count > 0 ? "error" : "warning"}
                    showIcon
                    style={{ marginBottom: 12 }}
                    message="专业规则尚未完成技术验证"
                    description="CEL 与计算规则已作为标准数据保存，但技术状态为待验证或未通过时不得进入规则执行链。后续技术验证服务通过后才可标记为可执行。"
                  />
                ) : null}
                {diagnostics.length > 0 ? (
                  <Alert
                    type={blockingDiagnostics.length > 0 ? "error" : "warning"}
                    showIcon
                    style={{ marginBottom: 12 }}
                    message={`导入诊断：${Number(selected.summary.warning_count ?? diagnostics.length)} 条，其中阻断 ${blockingDiagnosticCount} 条`}
                    description={
                      <Space direction="vertical" size={2}>
                        {diagnostics.slice(0, 20).map((item, index) => (
                          <Typography.Text key={`${String(item.code ?? "diagnostic")}-${index}`}>
                            {String(item.sheet_name ?? "")} 第 {String(item.row_number ?? "")} 行 ·
                            {String(item.code ?? "diagnostic")} · {String(item.message ?? "")}
                          </Typography.Text>
                        ))}
                        {diagnostics.length > 20 ? (
                          <Typography.Text type="secondary">
                            仅显示前 20 条诊断，请下载原始工作簿并结合完整导入摘要复核。
                          </Typography.Text>
                        ) : null}
                      </Space>
                    }
                  />
                ) : null}
                <Space wrap style={{ marginBottom: 12 }}>
                  <Tag>数据行 {selected.item_count}</Tag>
                  <Select
                    allowClear
                    showSearch
                    placeholder="选择对比版本"
                    style={{ minWidth: 190 }}
                    value={compareTargetId}
                    options={packages
                      .filter((item) => item.package_id !== selected.package_id)
                      .map((item) => ({
                        label: `V${item.version_number} · ${item.name}`,
                        value: item.package_id,
                      }))}
                    onChange={(value) => setCompareTargetId(value || undefined)}
                  />
                  <Button
                    size="small"
                    disabled={!compareTargetId}
                    loading={comparing}
                    onClick={() => void compareVersions()}
                  >
                    版本差异比较
                  </Button>
                  <Select
                    allowClear
                    showSearch
                    placeholder="全部主题"
                    style={{ minWidth: 190 }}
                    value={selectedSheetRole}
                    options={Object.keys(roleCoverage).map((role) => ({
                      label: role,
                      value: role,
                    }))}
                    onChange={(value) => void loadPackage(selected.package_id, value || undefined)}
                  />
                  <Tag color="success">已确认 {selected.confirmed_count}</Tag>
                  <Tag color="warning">待确认 {selected.pending_count}</Tag>
                  <Tag color={selected.technical_pending_count > 0 ? "warning" : "default"}>
                    技术待验证 {selected.technical_pending_count}
                  </Tag>
                  <Tag color={selected.technical_failed_count > 0 ? "error" : "default"}>
                    技术未通过 {selected.technical_failed_count}
                  </Tag>
                  <Tag color={selected.rejected_count > 0 ? "error" : "default"}>
                    已退回 {selected.rejected_count}
                  </Tag>
                  <Tag color={Number(selected.summary.blocking_error_count ?? 0) > 0 ? "error" : "default"}>
                    阻断错误 {Number(selected.summary.blocking_error_count ?? 0)}
                  </Tag>
                  <Tag>SHA-256 {selected.source_sha256.slice(0, 12)}…</Tag>
                  <Button size="small" icon={<Download size={13} />} onClick={() => void downloadSource()}>
                    下载原始工作簿
                  </Button>
                </Space>
                {selected.status === "draft" ? (
                  <Space wrap style={{ marginBottom: 8 }}>
                    <Typography.Text type="secondary">
                      已选择 {selectedItemIds.length} 条待审核记录（单次最多 200 条）
                    </Typography.Text>
                    <Button
                      size="small"
                      type="primary"
                      disabled={selectedItemIds.length === 0 || selectedItemIds.length > 200}
                      loading={bulkReviewing}
                      onClick={() => void reviewSelectedItems("confirmed")}
                    >
                      批量确认
                    </Button>
                    <Button
                      size="small"
                      danger
                      disabled={selectedItemIds.length === 0 || selectedItemIds.length > 200}
                      loading={bulkReviewing}
                      onClick={() => void reviewSelectedItems("rejected")}
                    >
                      批量退回
                    </Button>
                  </Space>
                ) : null}
                <Table
                  rowKey="item_id"
                  size="small"
                  rowSelection={{
                    selectedRowKeys: selectedItemIds,
                    onChange: (keys) => setSelectedItemIds(keys.map((key) => String(key))),
                    getCheckboxProps: (item) => ({
                      disabled: selected.status !== "draft" || item.review_state !== "pending",
                    }),
                  }}
                  columns={columns}
                  dataSource={items}
                  pagination={{ pageSize: 8, showSizeChanger: true }}
                  scroll={{ x: 1050 }}
                  expandable={{
                    onExpand: (expanded, item) => {
                      if (expanded && !itemEvents[item.item_id]) {
                        void loadItemEvents(item.item_id);
                      }
                    },
                    expandedRowRender: (item) => {
                      const history = itemEvents[item.item_id];
                      if (!history) {
                        return <Typography.Text type="secondary">正在加载审核记录…</Typography.Text>;
                      }
                      if (history.length === 0) {
                        return <Typography.Text type="secondary">暂无审核事件</Typography.Text>;
                      }
                      return (
                        <Space direction="vertical" size={4}>
                          {history.map((event) => (
                            <Typography.Text key={event.event_id}>
                              {event.from_state} → {event.to_state} · 操作人 {event.actor_user_id}
                              {event.comment ? ` · ${event.comment}` : ""}
                              {` · ${new Date(event.created_at * 1000).toLocaleString()}`}
                            </Typography.Text>
                          ))}
                        </Space>
                      );
                    },
                  }}
                />
                {itemHasMore ? (
                  <Button
                    block
                    style={{ marginTop: 8 }}
                    loading={loadingMoreItems}
                    onClick={() => void loadMoreItems()}
                  >
                    加载更多数据行（已加载 {items.length}/{selectedItemTotal}）
                  </Button>
                ) : null}
                <Card
                  size="small"
                  title="批次生命周期操作记录"
                  style={{ marginTop: 16 }}
                >
                  <Table
                    rowKey="event_id"
                    size="small"
                    pagination={false}
                    dataSource={events}
                    columns={[
                      {
                        title: "操作",
                        dataIndex: "event_type",
                        width: 110,
                        render: (value: AssetReviewStandardPackageEvent["event_type"]) =>
                          value === "imported"
                            ? "导入"
                            : value === "activated"
                              ? "启用"
                              : "归档",
                      },
                      {
                        title: "状态变化",
                        width: 150,
                        render: (_, event) =>
                          `${event.from_status || "—"} → ${event.to_status}`,
                      },
                      { title: "操作人 ID", dataIndex: "actor_user_id", width: 100 },
                      {
                        title: "时间",
                        dataIndex: "created_at",
                        render: (value: number) =>
                          new Date(value * 1000).toLocaleString(),
                      },
                      {
                        title: "详情",
                        dataIndex: "payload",
                        render: (value: Record<string, unknown>) =>
                          Object.entries(value)
                            .map(([key, item]) => `${key}: ${String(item)}`)
                            .join(" · ") || "—",
                      },
                    ]}
                  />
                </Card>
              </>
            )}
          </Card>
        </div>
      </Drawer>
    </>
  );
}
