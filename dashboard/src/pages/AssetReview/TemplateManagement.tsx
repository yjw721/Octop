import { useEffect, useState } from "react";
import { Button, Card, Col, Empty, Input, Row, Select, Space, Table, Tag, Typography, message } from "antd";
import { assetReviewApi, assetReviewDocumentApi, assetReviewTemplateApi } from "../../api/modules/assetReview";
import type { AssetReviewProject, AssetReviewDocument, AssetReviewReportTemplate } from "../../api/modules/assetReview";

const { Text, Paragraph } = Typography;

export default function TemplateManagement() {
  const [projects, setProjects] = useState<AssetReviewProject[]>([]);
  const [projectId, setProjectId] = useState<string>();
  const [documents, setDocuments] = useState<AssetReviewDocument[]>([]);
  const [templates, setTemplates] = useState<AssetReviewReportTemplate[]>([]);
  const [name, setName] = useState("");
  const [code, setCode] = useState("");
  const [businessType, setBusinessType] = useState("");
  const [templateDocumentId, setTemplateDocumentId] = useState<string>();
  const [dictionaryDocumentId, setDictionaryDocumentId] = useState<string>();
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    void assetReviewApi.listProjects().then(setProjects).catch(() => message.error("项目列表加载失败"));
  }, []);

  useEffect(() => {
    if (!projectId) {
      setDocuments([]);
      setTemplates([]);
      return;
    }
    let alive = true;
    Promise.all([assetReviewDocumentApi.list(projectId), assetReviewTemplateApi.list(projectId)])
      .then(([docs, items]) => {
        if (alive) {
          setDocuments(docs);
          setTemplates(items);
        }
      })
      .catch(() => { if (alive) message.error("项目资料或模板加载失败"); });
    return () => { alive = false; };
  }, [projectId]);

  const importTemplate = async () => {
    if (!projectId || !templateDocumentId || !dictionaryDocumentId) {
      message.warning("请选择项目、Word 报告模板和 Excel 字段字典");
      return;
    }
    setLoading(true);
    try {
      const imported = await assetReviewTemplateApi.import(projectId, {
        template_document_id: templateDocumentId,
        dictionary_document_id: dictionaryDocumentId,
        template_name: name,
        template_code: code,
        business_type: businessType,
      });
      setTemplates(await assetReviewTemplateApi.list(projectId));
      message.success("模板结构与变量映射已导入");
      if (imported.field_mapping.unmapped_count) {
        message.warning(imported.field_mapping.unmapped_count + " 个模板变量尚未纳入字段字典，需补充定义和确认");
      }
    } catch (error) {
      message.error(error instanceof Error ? error.message : "模板导入失败");
    } finally {
      setLoading(false);
    }
  };

  const docxOptions = documents.filter((item) => item.document_name.toLowerCase().endsWith(".docx"))
    .map((item) => ({ value: item.document_id, label: item.document_name }));
  const xlsxOptions = documents.filter((item) => item.document_name.toLowerCase().endsWith(".xlsx"))
    .map((item) => ({ value: item.document_id, label: item.document_name }));

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card title="从机构模板导入">
        <Paragraph type="secondary">
          先在“项目资料”上传机构 Word 报告模板（DOCX）和字段字典工作簿（XLSX）。系统提取模板标题、表格和变量，并根据字典中的系统字段名建立映射。未匹配变量不会被猜测定义，而是进入待确认清单。
        </Paragraph>
        <Row gutter={[12, 12]}>
          <Col xs={24} md={12}>
            <Text strong>评估项目</Text>
            <Select showSearch optionFilterProp="label" style={{ width: "100%", marginTop: 6 }}
              placeholder="选择评估项目" value={projectId} onChange={setProjectId}
              options={projects.map((item) => ({ value: item.project_id, label: (item.project_code ? item.project_code + " · " : "") + item.name }))} />
          </Col>
          <Col xs={24} md={12}>
            <Text strong>模板名称</Text>
            <Input value={name} onChange={(event) => setName(event.target.value)} style={{ marginTop: 6 }} maxLength={200} placeholder="输入机构报告模板名称" />
          </Col>
          <Col xs={24} md={12}>
            <Text strong>模板编码</Text>
            <Input value={code} onChange={(event) => setCode(event.target.value)} style={{ marginTop: 6 }} maxLength={80} placeholder="输入稳定的模板编码" />
          </Col>
          <Col xs={24} md={12}>
            <Text strong>业务类型</Text>
            <Input value={businessType} onChange={(event) => setBusinessType(event.target.value)} style={{ marginTop: 6 }} maxLength={120} placeholder="输入业务类型或业务分类编码" />
          </Col>
          <Col xs={24} md={12}>
            <Text strong>Word 报告模板（DOCX）</Text>
            <Select showSearch optionFilterProp="label" style={{ width: "100%", marginTop: 6 }}
              placeholder="选择已上传的 DOCX 模板" value={templateDocumentId}
              onChange={setTemplateDocumentId} options={docxOptions} />
          </Col>
          <Col xs={24} md={12}>
            <Text strong>字段字典（XLSX）</Text>
            <Select showSearch optionFilterProp="label" style={{ width: "100%", marginTop: 6 }}
              placeholder="选择已上传的 XLSX 字段字典" value={dictionaryDocumentId}
              onChange={setDictionaryDocumentId} options={xlsxOptions} />
          </Col>
        </Row>
        <Button type="primary" style={{ marginTop: 16 }} loading={loading}
          disabled={!projectId || !templateDocumentId || !dictionaryDocumentId}
          onClick={() => void importTemplate()}>分析并导入模板</Button>
      </Card>
      <Card title="已导入模板">
        <Table rowKey="template_id" dataSource={templates} pagination={{ pageSize: 8, showSizeChanger: false }}
          locale={{ emptyText: <Empty description="当前项目尚未导入报告模板" /> }}
          columns={[
            { title: "模板名称", dataIndex: "template_name", key: "template_name" },
            { title: "业务类型", dataIndex: "asset_category", key: "asset_category" },
            { title: "章节数", key: "sections", render: (_, item) => item.structure?.structure?.sections?.length || 0 },
            { title: "变量数", key: "variables", render: (_, item) => item.field_mapping?.mapping_count || 0 },
            { title: "已匹配", key: "mapped", render: (_, item) => <Tag color="success">{item.field_mapping?.mapped_count || 0}</Tag> },
            { title: "待补字典", key: "unmapped", render: (_, item) => <Tag color={(item.field_mapping?.unmapped_count || 0) ? "warning" : "success"}>{item.field_mapping?.unmapped_count || 0}</Tag> },
            { title: "版本", dataIndex: "version_no", key: "version_no", render: (value: number) => value ? "V" + value : "—" },
            { title: "状态", dataIndex: "status", key: "status", render: (value: string) => <Tag>{value === "draft" ? "草稿" : value}</Tag> },
          ]} scroll={{ x: 900 }} />
      </Card>
    </Space>
  );
}
