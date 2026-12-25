import { useCallback, useEffect, useMemo, useState } from "react";
import { Alert, Button, Card, Input, Select, Space, Table, Tag, Typography, message } from "antd";
import type { ColumnsType } from "antd/es/table";
import { Download, FileOutput, RefreshCw } from "lucide-react";
import { assetReviewApi, type AssetReviewReport, type AssetReviewReportTemplate } from "../../api/modules/assetReview";
import { saveBlobAsFile } from "../../utils/saveBlobAsFile";

type Props = { projectId: string; businessType: string };

export default function ReportsPanel({ projectId, businessType }: Props) {
  const [templates, setTemplates] = useState<AssetReviewReportTemplate[]>([]);
  const [reports, setReports] = useState<AssetReviewReport[]>([]);
  const [templateId, setTemplateId] = useState<string>();
  const [subjectKey, setSubjectKey] = useState("");
  const [periodKey, setPeriodKey] = useState("");
  const [loading, setLoading] = useState(false);
  const [generating, setGenerating] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [templateResult, reportResult] = await Promise.all([
        assetReviewApi.listReportTemplates(projectId),
        assetReviewApi.listReports(projectId),
      ]);
      const available = templateResult.items.filter(
        (item) => item.status === "published" && item.business_type === businessType,
      );
      setTemplates(available);
      setTemplateId((current) => current && available.some((item) => item.template_id === current)
        ? current : available[0]?.template_id);
      setReports(reportResult.items);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "报告草稿列表加载失败");
    } finally {
      setLoading(false);
    }
  }, [projectId, businessType]);

  useEffect(() => { void load(); }, [load]);

  const generate = async () => {
    if (!templateId) return;
    setGenerating(true);
    try {
      const result = await assetReviewApi.generateReportDraft(projectId, {
        template_id: templateId,
        ...(subjectKey.trim() ? { subject_key: subjectKey.trim() } : {}),
        ...(periodKey.trim() ? { period_key: periodKey.trim() } : {}),
      });
      message.success("报告初稿文件已生成");
      setReports((current) => [result.report, ...current]);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "报告初稿生成失败");
    } finally {
      setGenerating(false);
    }
  };

  const download = useCallback(async (report: AssetReviewReport) => {
    try {
      const blob = await assetReviewApi.downloadReport(report.report_id);
      saveBlobAsFile(blob, \`\${report.template_code}-draft-v\${report.version}.docx\`);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "报告文件下载失败");
    }
  }, []);

  const columns: ColumnsType<AssetReviewReport> = useMemo(() => [
    { title: "报告模板", dataIndex: "template_name" },
    { title: "版本", dataIndex: "version", width: 80, render: (value: number) => \`v\${value}\` },
    { title: "已确认事实", dataIndex: ["generation_summary", "confirmed_fact_count"], width: 110 },
    {
      title: "变量填充",
      width: 150,
      render: (_, row) => \`\${row.generation_summary.resolved_variable_count}/\${row.generation_summary.variable_count}\`,
    },
    {
      title: "待补充变量",
      width: 110,
      render: (_, row) => row.generation_summary.unresolved_variables.length,
    },
    {
      title: "章节",
      width: 100,
      render: (_, row) => \`\${row.generation_summary.sections_pending_content} 章待写\`,
    },
    {
      title: "状态",
      dataIndex: "status",
      width: 90,
      render: (value: string) => <Tag color={value === "draft" ? "processing" : "default"}>{value === "draft" ? "初稿" : value}</Tag>,
    },
    {
      title: "操作",
      width: 100,
      render: (_, row) => <Button size="small" icon={<Download size={14} />} onClick={() => void download(row)}>下载 DOCX</Button>,
    },
  ], [download]);

  return (
    <Card
      title="报告初稿"
      extra={<Button size="small" icon={<RefreshCw size={14} />} onClick={() => void load()}>刷新</Button>}
      style={{ marginBottom: 16 }}
    >
      <Space wrap style={{ marginBottom: 12 }}>
        <Select
          style={{ minWidth: 260 }}
          placeholder="选择已发布报告模板"
          value={templateId}
          onChange={setTemplateId}
          options={templates.map((item) => ({ value: item.template_id, label: \`\${item.name} · \${item.template_code} v\${item.version}\` }))}
        />
        <Input style={{ width: 180 }} placeholder="对象标识（可选）" value={subjectKey} onChange={(event) => setSubjectKey(event.target.value)} />
        <Input style={{ width: 160 }} placeholder="评估期间（可选）" value={periodKey} onChange={(event) => setPeriodKey(event.target.value)} />
        <Button type="primary" icon={<FileOutput size={14} />} loading={generating} disabled={!templateId} onClick={() => void generate()}>生成报告初稿</Button>
      </Space>
      <Alert
        type="info"
        showIcon
        message="当前版本执行模板变量填充和章节上下文装配，不自动撰写专业叙述或形成评估结论。未匹配变量保留在 DOCX 中，供评估人员补充。"
        style={{ marginBottom: 12 }}
      />
      <Table rowKey="report_id" size="small" loading={loading} columns={columns} dataSource={reports} pagination={{ pageSize: 8 }} />
      {reports[0]?.generation_summary.unresolved_variables.length ? (
        <Typography.Text type="secondary">最近一次初稿尚有变量待补充：{reports[0].generation_summary.unresolved_variables.join("、")}</Typography.Text>
      ) : null}
    </Card>
  );
}
