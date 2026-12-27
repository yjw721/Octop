import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Alert,
  AutoComplete,
  Button,
  Card,
  Descriptions,
  Drawer,
  Empty,
  Form,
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
import { Download, FilePlus2, RefreshCw } from "lucide-react";
import {
  assetReviewApi,
  type AssetReviewDocument,
  type AssetReviewReportTemplate,
  type AssetReviewTemplateEvent,
  type AssetReviewTemplateVariable,
} from "../../api/modules/assetReview";
import { saveBlobAsFile } from "../../utils/saveBlobAsFile";

type Props = {
  projectId: string;
  businessType: string;
  documents: AssetReviewDocument[];
};

type RegisterForm = {
  source_document_id: string;
  template_code: string;
  name: string;
  business_type: string;
  report_type: string;
};

type MappingForm = {
  mapping_status: "mapped" | "ignored";
  field_code?: string;
  comment?: string;
};

function templateEventLabel(value: string): string {
  const labels: Record<string, string> = {
    created: "模板登记",
    variable_mapping_reviewed: "变量映射审核",
    published: "模板发布",
    retired_by_new_version: "旧版本退役",
  };
  return labels[value] ?? value;
}

function formatVariableLocation(location: Record<string, unknown>): string {
  const parts = [
    location.part ? String(location.part) : "",
    location.section ? `第 ${location.section} 节` : "",
    location.table ? `表格 ${location.table}` : "",
    location.row ? `行 ${location.row}` : "",
    location.cell ? `单元格 ${location.cell}` : "",
    location.paragraph ? `段落 ${location.paragraph}` : "",
  ].filter(Boolean);
  return parts.join(" / ") || "未提供定位信息";
}

export default function ReportTemplatesPanel({ projectId, businessType, documents }: Props) {
  const [templates, setTemplates] = useState<AssetReviewReportTemplate[]>([]);
  const [detail, setDetail] = useState<AssetReviewReportTemplate | null>(null);
  const [events, setEvents] = useState<AssetReviewTemplateEvent[]>([]);
  const [suggestions, setSuggestions] = useState<Record<string, string[]>>({});
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [registerOpen, setRegisterOpen] = useState(false);
  const [mappingOpen, setMappingOpen] = useState(false);
  const [testOpen, setTestOpen] = useState(false);
  const [testValuesText, setTestValuesText] = useState("{}");
  const [testResult, setTestResult] = useState<{ test_passed: boolean; unresolved_variables: string[]; message: string } | null>(null);
  const [activeVariable, setActiveVariable] = useState<AssetReviewTemplateVariable | null>(null);
  const [registerForm] = Form.useForm<RegisterForm>();
  const [mappingForm] = Form.useForm<MappingForm>();
  const templateRequestId = useRef(0);
  const detailRequestId = useRef(0);
  const activeProjectIdRef = useRef(projectId);
  activeProjectIdRef.current = projectId;

  const docxOptions = useMemo(
    () => documents
      .filter((document) => document.filename.toLowerCase().endsWith(".docx"))
      .map((document) => ({ value: document.document_id, label: document.filename })),
    [documents],
  );

  const loadTemplates = useCallback(async () => {
    const requestId = ++templateRequestId.current;
    setLoading(true);
    try {
      const result = await assetReviewApi.listReportTemplates(projectId);
      if (requestId === templateRequestId.current) {
        setTemplates(result.items);
      }
    } catch (error) {
      if (requestId === templateRequestId.current) {
        message.error(error instanceof Error ? error.message : "报告模板列表加载失败");
      }
    } finally {
      if (requestId === templateRequestId.current) {
        setLoading(false);
      }
    }
  }, [projectId]);

  useEffect(() => {
    setTemplates([]);
    setDetail(null);
    setEvents([]);
    setSuggestions({});
    void loadTemplates();
    return () => {
      templateRequestId.current += 1;
      detailRequestId.current += 1;
    };
  }, [loadTemplates]);

  const openDetail = async (template: AssetReviewReportTemplate) => {
    const requestId = ++detailRequestId.current;
    try {
      const [result, eventResult] = await Promise.all([
        assetReviewApi.getReportTemplate(template.template_id),
        assetReviewApi.listReportTemplateEvents(template.template_id),
      ]);
      if (requestId !== detailRequestId.current) return;
      setDetail(result.template);
      setSuggestions(result.mapping_suggestions);
      setEvents(eventResult.items);
      setTestResult(null);
    } catch (error) {
      if (requestId === detailRequestId.current) {
        message.error(error instanceof Error ? error.message : "模板详情加载失败");
      }
    }
  };

  const registerTemplate = async (values: RegisterForm) => {
    const requestedProjectId = projectId;
    setSaving(true);
    try {
      const result = await assetReviewApi.registerReportTemplate(requestedProjectId, {
        ...values,
        template_code: values.template_code.trim(),
        name: values.name.trim(),
        business_type: values.business_type.trim(),
        report_type: values.report_type.trim(),
      });
      if (activeProjectIdRef.current !== requestedProjectId) return;
      setRegisterOpen(false);
      registerForm.resetFields();
      await loadTemplates();
      if (activeProjectIdRef.current !== requestedProjectId) return;
      await openDetail(result.template);
      message.success("模板已登记为草稿，变量需要逐项确认");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "模板登记失败");
    } finally {
      setSaving(false);
    }
  };

  const openMapping = (variable: AssetReviewTemplateVariable) => {
    setActiveVariable(variable);
    mappingForm.setFieldsValue({
      mapping_status: variable.mapping_status === "ignored" ? "ignored" : "mapped",
      field_code: variable.field_code ?? suggestions[variable.variable_name]?.[0],
      comment: variable.mapping_comment ?? "",
    });
    setMappingOpen(true);
  };

  const saveMapping = async (values: MappingForm) => {
    if (!detail || !activeVariable) return;
    const requestId = detailRequestId.current;
    setSaving(true);
    try {
      await assetReviewApi.mapReportTemplateVariable(
        detail.template_id,
        activeVariable.variable_name,
        {
          mapping_status: values.mapping_status,
          field_code: values.mapping_status === "mapped" ? values.field_code?.trim() : undefined,
          comment: values.comment?.trim() ?? "",
        },
      );
      if (requestId !== detailRequestId.current) return;
      setMappingOpen(false);
      const [refreshed, eventResult] = await Promise.all([
        assetReviewApi.getReportTemplate(detail.template_id),
        assetReviewApi.listReportTemplateEvents(detail.template_id),
      ]);
      if (requestId !== detailRequestId.current) return;
      setDetail(refreshed.template);
      setSuggestions(refreshed.mapping_suggestions);
      setEvents(eventResult.items);
      await loadTemplates();
      message.success("变量处理结果已保存");
    } catch (error) {
      if (requestId === detailRequestId.current) {
        message.error(error instanceof Error ? error.message : "变量映射保存失败");
      }
    } finally {
      setSaving(false);
    }
  };

  const runTemplateTest = async () => {
    if (!detail) return;
    const requestId = detailRequestId.current;
    let values: Record<string, unknown>;
    try {
      const parsed: unknown = JSON.parse(testValuesText);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        throw new Error("测试值必须是 JSON 对象");
      }
      values = parsed as Record<string, unknown>;
    } catch (error) {
      message.error(error instanceof Error ? error.message : "测试值 JSON 格式错误");
      return;
    }
    setSaving(true);
    try {
      const result = await assetReviewApi.testReportTemplate(detail.template_id, values);
      if (requestId !== detailRequestId.current) return;
      setTestResult(result);
      if (result.test_passed) {
        message.success("模板试渲染检查通过");
      } else {
        message.warning("模板试渲染存在未解析变量");
      }
    } catch (error) {
      if (requestId === detailRequestId.current) {
        message.error(error instanceof Error ? error.message : "模板试渲染失败");
      }
    } finally {
      setSaving(false);
    }
  };

  const downloadTemplatePreview = async () => {
    if (!detail) return;
    const requestId = detailRequestId.current;
    let values: Record<string, unknown>;
    try {
      const parsed: unknown = JSON.parse(testValuesText);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        throw new Error("测试值必须是 JSON 对象");
      }
      values = parsed as Record<string, unknown>;
    } catch (error) {
      message.error(error instanceof Error ? error.message : "测试值 JSON 格式错误");
      return;
    }
    setSaving(true);
    try {
      const blob = await assetReviewApi.downloadReportTemplatePreview(
        detail.template_id,
        values,
      );
      if (requestId !== detailRequestId.current) return;
      saveBlobAsFile(blob, `${detail.template_code}-preview.docx`);
    } catch (error) {
      if (requestId === detailRequestId.current) {
        message.error(error instanceof Error ? error.message : "模板预览下载失败");
      }
    } finally {
      setSaving(false);
    }
  };

  const publishTemplate = () => {
    if (!detail) return;
    const requestId = detailRequestId.current;
    Modal.confirm({
      title: "发布报告模板",
      content: "发布后该版本将作为正式模板。所有变量必须已映射到当前有效字段字典，或由专业人员明确标记为忽略。",
      okText: "确认发布",
      cancelText: "取消",
      onOk: async () => {
        try {
          await assetReviewApi.publishReportTemplate(detail.template_id);
          const [refreshed, eventResult] = await Promise.all([
            assetReviewApi.getReportTemplate(detail.template_id),
            assetReviewApi.listReportTemplateEvents(detail.template_id),
          ]);
          if (requestId !== detailRequestId.current) return;
          setDetail(refreshed.template);
          setEvents(eventResult.items);
          await loadTemplates();
          message.success("报告模板已发布");
        } catch (error) {
          message.error(error instanceof Error ? error.message : "模板发布失败");
          throw error;
        }
      },
    });
  };

  const downloadTemplate = async (template: AssetReviewReportTemplate) => {
    try {
      const blob = await assetReviewApi.downloadReportTemplate(template.template_id);
      saveBlobAsFile(blob, `${template.template_code}-v${template.version}.docx`);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "模板源文件下载失败");
    }
  };

  const variableColumns: ColumnsType<AssetReviewTemplateVariable> = [
    {
      title: "模板变量",
      dataIndex: "variable_name",
      width: 220,
      render: (value: string) => <Typography.Text code>{value}</Typography.Text>,
    },
    { title: "出现次数", dataIndex: "occurrence_count", width: 90 },
    {
      title: "映射字段",
      dataIndex: "field_code",
      render: (value: string | null | undefined, row) =>
        value || (row.mapping_status === "ignored" ? "明确忽略" : "尚未映射"),
    },
    {
      title: "状态",
      dataIndex: "mapping_status",
      width: 100,
      render: (value: AssetReviewTemplateVariable["mapping_status"]) => (
        <Tag color={value === "mapped" ? "success" : value === "ignored" ? "default" : "warning"}>
          {value === "mapped" ? "已映射" : value === "ignored" ? "已忽略" : "待确认"}
        </Tag>
      ),
    },
    {
      title: "操作",
      width: 100,
      render: (_, row) => (
        <Button size="small" disabled={detail?.status !== "draft"} onClick={() => openMapping(row)}>
          处理
        </Button>
      ),
    },
  ];

  const eventColumns: ColumnsType<AssetReviewTemplateEvent> = [
    {
      title: "事件",
      dataIndex: "event_type",
      width: 170,
      render: (value: string) => templateEventLabel(value),
    },
    {
      title: "时间",
      dataIndex: "created_at",
      width: 170,
      render: (value: number) => new Date(value * 1000).toLocaleString(),
    },
    { title: "操作人 ID", dataIndex: "actor_user_id", width: 100 },
    {
      title: "事件详情",
      dataIndex: "payload",
      render: (value: Record<string, unknown>) => (
        <Typography.Text type="secondary">
          {Object.entries(value).map(([key, item]) =>
            `${key}: ${typeof item === "string" ? item : JSON.stringify(item)}`
          ).join("；")}
        </Typography.Text>
      ),
    },
  ];

  const templateColumns: ColumnsType<AssetReviewReportTemplate> = [
    {
      title: "模板名称",
      dataIndex: "name",
      render: (value: string, row) => (
        <Button type="link" style={{ padding: 0 }} onClick={() => void openDetail(row)}>
          {value}
        </Button>
      ),
    },
    { title: "模板编码", dataIndex: "template_code", width: 160 },
    { title: "类型", dataIndex: "report_type", width: 130 },
    { title: "版本", dataIndex: "version", width: 70, render: (value: number) => `v${value}` },
    {
      title: "变量",
      dataIndex: "variable_count",
      width: 90,
      render: (value: number, row) => `${value} 项 / 待处理 ${row.pending_count}`,
    },
    {
      title: "状态",
      dataIndex: "status",
      width: 100,
      render: (value: AssetReviewReportTemplate["status"]) => (
        <Tag color={value === "published" ? "success" : value === "draft" ? "warning" : "default"}>
          {value === "published" ? "已发布" : value === "draft" ? "草稿" : "已停用"}
        </Tag>
      ),
    },
    {
      title: "操作",
      width: 90,
      render: (_, row) => (
        <Button size="small" icon={<Download size={13} />} onClick={() => void downloadTemplate(row)}>
          源文件
        </Button>
      ),
    },
  ];

  return (
    <>
      <Card
        title="报告模板管理"
        style={{ marginBottom: 16 }}
        extra={
          <Space>
            <Button icon={<RefreshCw size={14} />} onClick={() => void loadTemplates()}>刷新</Button>
            <Button
              type="primary"
              icon={<FilePlus2 size={14} />}
              disabled={docxOptions.length === 0}
              onClick={() => {
                registerForm.setFieldsValue({ business_type: businessType });
                setRegisterOpen(true);
              }}
            >
              登记 Word 模板
            </Button>
          </Space>
        }
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="模板按项目业务类型、模板编码和版本管理。变量映射只提供精确匹配建议，不会自动确认；固定叙述不会自动改写。"
        />
        <Table
          rowKey="template_id"
          size="small"
          loading={loading}
          columns={templateColumns}
          dataSource={templates}
          pagination={{ pageSize: 5 }}
          scroll={{ x: 900 }}
        />
      </Card>

      <Modal
        title="登记 Word 报告模板"
        open={registerOpen}
        onCancel={() => setRegisterOpen(false)}
        onOk={() => registerForm.submit()}
        confirmLoading={saving}
        destroyOnClose
      >
        <Form form={registerForm} layout="vertical" onFinish={registerTemplate}>
          <Form.Item name="source_document_id" label="项目 DOCX 资料" rules={[{ required: true }]}>
            <Select showSearch optionFilterProp="label" options={docxOptions} placeholder="先在项目资料中上传 DOCX 模板" />
          </Form.Item>
          <Form.Item name="template_code" label="模板编码" rules={[{ required: true, whitespace: true }]}>
            <Input maxLength={100} placeholder="例如 GOODWILL-REPORT" />
          </Form.Item>
          <Form.Item name="name" label="模板名称" rules={[{ required: true, whitespace: true }]}>
            <Input maxLength={200} />
          </Form.Item>
          <Form.Item name="business_type" label="业务类型" rules={[{ required: true, whitespace: true }]}>
            <Input maxLength={100} disabled />
          </Form.Item>
          <Form.Item name="report_type" label="文档类型" rules={[{ required: true, whitespace: true }]}>
            <Select options={[
              { value: "valuation_report", label: "资产评估报告" },
              { value: "valuation_explanation", label: "资产评估说明" },
              { value: "other", label: "其他文档" },
            ]} />
          </Form.Item>
        </Form>
      </Modal>

      <Drawer
        title={detail ? `${detail.name} · v${detail.version}` : "模板详情"}
        open={Boolean(detail)}
        onClose={() => {
          detailRequestId.current += 1;
          setDetail(null);
          setEvents([]);
          setSuggestions({});
          setTestResult(null);
        }}
        width={860}
        extra={
          detail?.status === "draft" ? (
            <Space>
              <Button onClick={() => { setTestResult(null); setTestValuesText("{}"); setTestOpen(true); }}>
                试渲染检查
              </Button>
              <Button type="primary" disabled={detail.pending_count > 0} onClick={publishTemplate}>
                发布模板
              </Button>
            </Space>
          ) : null
        }
      >
        {detail ? (
          <Space direction="vertical" style={{ width: "100%" }} size={16}>
            <Descriptions size="small" bordered column={2}>
              <Descriptions.Item label="模板编码">{detail.template_code}</Descriptions.Item>
              <Descriptions.Item label="业务类型">{detail.business_type}</Descriptions.Item>
              <Descriptions.Item label="文档类型">{detail.report_type}</Descriptions.Item>
              <Descriptions.Item label="状态">{detail.status}</Descriptions.Item>
              <Descriptions.Item label="段落数">{detail.structure.paragraph_count ?? 0}</Descriptions.Item>
              <Descriptions.Item label="表格数">{detail.structure.table_count ?? 0}</Descriptions.Item>
            </Descriptions>
            <div>
              <Typography.Title level={5}>识别到的章节标题</Typography.Title>
              {(detail.structure.headings ?? []).length === 0 ? (
                <Empty description="未识别到 Word 标题样式；不会推测章节结构" />
              ) : (
                <Space wrap>
                  {(detail.structure.headings ?? []).map((heading, index) => (
                    <Tag key={index}>{heading.text}</Tag>
                  ))}
                </Space>
              )}
            </div>
            <div>
              <Typography.Title level={5}>模板变量映射</Typography.Title>
              <Alert
                type="warning"
                showIcon
                style={{ marginBottom: 12 }}
                message={`共识别 ${detail.variable_count} 个变量，尚有 ${detail.pending_count} 个待处理。未确认字段不会进入正式报告填充。`}
              />
              <Table
                rowKey="variable_id"
                size="small"
                columns={variableColumns}
                dataSource={detail.variables ?? []}
                pagination={{ pageSize: 10 }}
                scroll={{ x: 650 }}
              />
            </div>
            <div>
              <Typography.Title level={5}>模板操作历史</Typography.Title>
              <Table
                rowKey="event_id"
                size="small"
                columns={eventColumns}
                dataSource={events}
                pagination={{ pageSize: 5 }}
                scroll={{ x: 760 }}
              />
            </div>
          </Space>
        ) : null}
      </Drawer>

      <Modal
        title="模板试渲染检查"
        open={testOpen}
        onCancel={() => setTestOpen(false)}
        onOk={() => void runTemplateTest()}
        confirmLoading={saving}
        okText="运行检查"
        cancelText="关闭"
        destroyOnClose
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="输入临时测试值，键为标准字段编码。测试值只用于内存试渲染，不会写入项目事实或正式报告。"
        />
        <Input.TextArea
          rows={8}
          value={testValuesText}
          onChange={(event) => {
            setTestValuesText(event.target.value);
            setTestResult(null);
          }}
          placeholder={'例如：{\n  "VALUATION_DATE": "2026-12-31"\n}'}
        />
        {testResult?.test_passed ? (
          <Button
            type="primary"
            style={{ marginTop: 12 }}
            loading={saving}
            onClick={() => void downloadTemplatePreview()}
          >
            下载试渲染 DOCX
          </Button>
        ) : null}
        {testResult ? (
          <Alert
            style={{ marginTop: 12 }}
            type={testResult.test_passed ? "success" : "warning"}
            showIcon
            message={testResult.message}
            description={testResult.unresolved_variables.length
              ? `未解析变量：${testResult.unresolved_variables.join("、")}`
              : "所有模板变量均已解析。"}
          />
        ) : null}
      </Modal>

      <Modal
        title={activeVariable ? `处理变量：${activeVariable.variable_name}` : "变量映射"}
        open={mappingOpen}
        onCancel={() => setMappingOpen(false)}
        onOk={() => mappingForm.submit()}
        confirmLoading={saving}
        destroyOnClose
      >
        {activeVariable?.locations?.length ? (
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 12 }}
            message={`模板原文位置（共 ${activeVariable.locations.length} 处，最多展示 10 处）`}
            description={
              <Space wrap>
                {activeVariable.locations.slice(0, 10).map((location, index) => (
                  <Tag key={index}>{formatVariableLocation(location)}</Tag>
                ))}
              </Space>
            }
          />
        ) : null}
        <Form form={mappingForm} layout="vertical" onFinish={saveMapping}>
          <Form.Item name="mapping_status" label="处理方式" rules={[{ required: true }]}>
            <Select options={[
              { value: "mapped", label: "映射到已确认字段" },
              { value: "ignored", label: "明确忽略（固定叙述或非数据变量）" },
            ]} />
          </Form.Item>
          <Form.Item noStyle shouldUpdate={(previous, current) => previous.mapping_status !== current.mapping_status}>
            {({ getFieldValue }) => getFieldValue("mapping_status") === "mapped" ? (
              <Form.Item name="field_code" label="标准字段编码" rules={[{ required: true, whitespace: true }]}>
                <AutoComplete
                  allowClear
                  options={(activeVariable ? suggestions[activeVariable.variable_name] ?? [] : []).map((code) => ({
                    value: code,
                    label: code,
                  }))}
                  placeholder="选择精确匹配建议，或手动输入字段编码"
                  filterOption={(input, option) =>
                    String(option?.value ?? "").toLowerCase().includes(input.toLowerCase())
                  }
                />
              </Form.Item>
            ) : null}
          </Form.Item>
          <Form.Item name="comment" label="处理说明">
            <Input.TextArea rows={3} maxLength={4000} />
          </Form.Item>
        </Form>
        <Typography.Text type="secondary">
          字段编码必须存在于当前已启用且经过专业确认的机构字段字典。忽略变量必须填写理由。
        </Typography.Text>
      </Modal>
    </>
  );
}
